"""Genuine TCP binary Modbus server & TCP IEEE-488.2 SCPI SMU server with plant physics."""

from __future__ import annotations

import asyncio
import collections
import contextlib
import math
import random
import struct
import time
from dataclasses import dataclass, field
from typing import Any

from examples.bhms.hifi_lab.chips import INA219Chip


class TcpByteChannel:
    """Real TCP socket implementation of :class:`bhms.drivers.serial.AsyncByteChannel`."""

    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port
        self.reader: asyncio.StreamReader | None = None
        self.writer: asyncio.StreamWriter | None = None
        self.is_open = False
        self.bytes_tx = 0
        self.bytes_rx = 0

    async def open(self) -> None:
        if self.is_open:
            return
        self.reader, self.writer = await asyncio.open_connection(self.host, self.port)
        self.is_open = True

    async def close(self) -> None:
        self.is_open = False
        if self.writer is not None:
            self.writer.close()
            with contextlib.suppress(Exception):
                await self.writer.wait_closed()
        self.reader = None
        self.writer = None

    async def write(self, data: bytes) -> None:
        if not self.is_open or self.writer is None:
            raise OSError("TCP byte channel is closed")
        self.writer.write(data)
        await self.writer.drain()
        self.bytes_tx += len(data)

    async def read_until(self, delimiter: bytes = b"\n", *, timeout_s: float = 1.0) -> bytes:
        if not self.is_open or self.reader is None:
            raise OSError("TCP byte channel is closed")
        out = await asyncio.wait_for(self.reader.readuntil(delimiter), timeout=timeout_s)
        self.bytes_rx += len(out)
        return out


@dataclass
class ModbusStats:
    frames_rx: int = 0
    frames_tx: int = 0
    bytes_rx: int = 0
    bytes_tx: int = 0
    exceptions: int = 0


class ModbusThermalServer:
    """Binary Modbus TCP server driving a 2-node coupled PID thermal reactor ODE."""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        unit_id: int = 1,
        ambient_c: float = 23.0,
        ina219: INA219Chip | None = None,
        time_scale: float = 18.0,
        seed: int = 4402,
    ) -> None:
        self.host = host
        self.port = port
        self.unit_id = unit_id
        self.ambient_c = ambient_c
        self.ina219 = ina219
        self.time_scale = time_scale
        self.overtemp_c = 175.0
        self.max_setpoint_c = 150.0
        self._rng = random.Random(seed)

        # 2-node thermal plant state
        self.t_sample_c = ambient_c
        self.t_block_c = ambient_c
        self.c_block_jk = 18.0
        self.c_sample_jk = 26.0
        self.g_couple_wk = 5.5
        self.g_loss_wk = 0.55
        self.p_max_w = 190.0

        # Controller state
        self.heater_enabled = False
        self.overtemp_trip = False
        self.mode = 1  # 0=OFF, 1=PID_AUTO, 2=COOL_BOOST
        self.setpoint_c = 25.0
        self.fan_permille = 200
        self.kp = 24.0
        self.ki = 1.2
        self.kd = 4.0
        self.kp_i = 0.0
        self._integral = 0.0
        self._prev_err = 0.0
        self.heater_duty_permille = 0
        self.heater_power_w = 0.0

        self.stats = ModbusStats()
        self._server: asyncio.AbstractServer | None = None
        self._ode_task: asyncio.Task[None] | None = None
        self._client_tasks: set[asyncio.Task[None]] = set()
        self._last_t = time.monotonic()

    def _track_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.create_task(self._handle_client(reader, writer))
        self._client_tasks.add(task)
        task.add_done_callback(self._client_tasks.discard)

    async def start(self) -> int:
        self._server = await asyncio.start_server(self._track_client, self.host, self.port)
        sock = self._server.sockets[0]
        self.port = int(sock.getsockname()[1])
        self._last_t = time.monotonic()
        self._ode_task = asyncio.create_task(self._ode_loop())
        return self.port

    async def close(self) -> None:
        if self._ode_task is not None:
            self._ode_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._ode_task
            self._ode_task = None
        for task in list(self._client_tasks):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self._client_tasks.clear()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _ode_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(0.025)
                now = time.monotonic()
                dt = max(0.0, min(0.1, now - self._last_t))
                self._last_t = now
                self.step_dt(dt * self.time_scale)
        except asyncio.CancelledError:
            raise

    def step_dt(self, dt_s: float) -> None:
        """Advance the 2-node thermal PID plant synchronously by *dt_s* simulated seconds."""
        if dt_s <= 0.0:
            return
        substeps = max(1, math.ceil(dt_s / 0.1))
        h = dt_s / substeps
        for _ in range(substeps):
            if self.t_block_c >= self.overtemp_c:
                self.overtemp_trip = True
                self.heater_enabled = False

            if self.heater_enabled and not self.overtemp_trip and self.mode == 1:
                err = self.setpoint_c - self.t_sample_c
                # Feedforward steady-state power + PID feedback
                u_p = self.kp * err
                d_err = (err - self._prev_err) / max(1e-4, h)
                self._prev_err = err
                cand_i = max(-60.0, min(60.0, self._integral + self.ki * err * h))
                raw_pct = 0.014 * max(0.0, self.setpoint_c - self.ambient_c) + (u_p + cand_i + self.kd * d_err) / 100.0
                # Anti-windup
                if 0.0 <= raw_pct <= 1.0:
                    self._integral = cand_i
                duty = max(0.0, min(1.0, raw_pct))
                # Auto fan assist if cooling below current sample temperature
                if err < -0.5:
                    self.fan_permille = max(self.fan_permille, 850)
                elif abs(err) < 0.3:
                    self.fan_permille = min(self.fan_permille, 200)
            else:
                duty = 0.0
                if self.mode == 2:
                    self.fan_permille = 1000

            self.heater_duty_permille = round(duty * 1000.0)
            self.heater_power_w = duty * self.p_max_w

            g_fan = (self.fan_permille / 1000.0) * 2.6
            q_couple = self.g_couple_wk * (self.t_block_c - self.t_sample_c)
            q_block_loss = 0.25 * (self.t_block_c - self.ambient_c)
            q_sample_loss = (self.g_loss_wk + g_fan) * (self.t_sample_c - self.ambient_c)

            dt_block = (self.heater_power_w - q_couple - q_block_loss) / self.c_block_jk
            dt_sample = (q_couple - q_sample_loss) / self.c_sample_jk

            self.t_block_c += dt_block * h
            self.t_sample_c += dt_sample * h

        if self.ina219 is not None:
            current_a = (self.heater_power_w / 24.0) + (self.fan_permille / 1000.0) * 0.35 + 0.12
            self.ina219.set_load(bus_v=24.0, current_a=current_a)

    def _read_input_reg(self, addr: int) -> int | None:
        if addr == 0:
            noisy = self.t_sample_c + self._rng.gauss(0.0, 0.01)
            return struct.unpack(">H", struct.pack(">h", max(-32768, min(32767, round(noisy * 100)))))[0]
        if addr == 1:
            return struct.unpack(">H", struct.pack(">h", max(-32768, min(32767, round(self.t_block_c * 100)))))[0]
        if addr == 2:
            return max(0, min(65535, round(self.heater_power_w * 10)))
        if addr == 3:
            return max(0, min(1000, self.heater_duty_permille))
        if addr == 4:
            return max(0, min(1000, self.fan_permille))
        if addr == 5:
            settled = 1 if abs(self.t_sample_c - self.setpoint_c) <= 0.4 else 0
            return (1 if self.heater_enabled else 0) | (2 if self.overtemp_trip else 0) | (4 if settled else 0)
        return None

    def _read_holding_reg(self, addr: int) -> int | None:
        if addr == 0:
            return round(self.setpoint_c * 100)
        if addr == 1:
            return self.mode
        if addr == 2:
            return self.fan_permille
        if addr == 3:
            return round(self.kp * 10)
        if addr == 4:
            return round(self.ki * 100)
        if addr == 5:
            return round(self.kd * 10)
        return None

    def _write_holding_reg(self, addr: int, val: int) -> int | None:
        """Return Modbus exception code on invalid value/address, else None."""
        if addr == 0:
            sp = val / 100.0
            if not (10.0 <= sp <= self.max_setpoint_c):
                return 0x03
            self.setpoint_c = sp
            return None
        if addr == 1:
            if val not in (0, 1, 2):
                return 0x03
            self.mode = val
            if val == 0:
                self.heater_enabled = False
            elif val == 2:
                self.heater_enabled = False
                self.fan_permille = 1000
            return None
        if addr == 2:
            if not (0 <= val <= 1000):
                return 0x03
            self.fan_permille = val
            return None
        if addr == 3:
            self.kp = val / 10.0
            return None
        if addr == 4:
            self.ki = val / 100.0
            return None
        if addr == 5:
            self.kd = val / 10.0
            return None
        return 0x02

    def _process_pdu(self, pdu: bytes) -> bytes:
        if not pdu:
            return bytes([0x80, 0x01])
        fc = pdu[0]
        if fc == 0x03 and len(pdu) == 5:  # Read Holding Registers
            start, count = struct.unpack(">HH", pdu[1:5])
            if count < 1 or count > 125:
                return bytes([fc | 0x80, 0x03])
            vals = []
            for a in range(start, start + count):
                v = self._read_holding_reg(a)
                if v is None:
                    return bytes([fc | 0x80, 0x02])
                vals.append(v)
            return bytes([fc, count * 2]) + b"".join(struct.pack(">H", v) for v in vals)

        if fc == 0x04 and len(pdu) == 5:  # Read Input Registers
            start, count = struct.unpack(">HH", pdu[1:5])
            if count < 1 or count > 125:
                return bytes([fc | 0x80, 0x03])
            vals = []
            for a in range(start, start + count):
                v = self._read_input_reg(a)
                if v is None:
                    return bytes([fc | 0x80, 0x02])
                vals.append(v)
            return bytes([fc, count * 2]) + b"".join(struct.pack(">H", v) for v in vals)

        if fc == 0x05 and len(pdu) == 5:  # Write Single Coil
            addr, val = struct.unpack(">HH", pdu[1:5])
            if val not in (0x0000, 0xFF00):
                return bytes([fc | 0x80, 0x03])
            state = val == 0xFF00
            if addr == 0:
                if self.overtemp_trip and state:
                    return bytes([fc | 0x80, 0x04])
                self.heater_enabled = state
                return pdu
            if addr == 1:
                if state and self.t_block_c < 95.0:
                    self.overtemp_trip = False
                return pdu
            return bytes([fc | 0x80, 0x02])

        if fc == 0x06 and len(pdu) == 5:  # Write Single Register
            addr, val = struct.unpack(">HH", pdu[1:5])
            exc = self._write_holding_reg(addr, val)
            if exc is not None:
                return bytes([fc | 0x80, exc])
            return pdu

        if fc == 0x10 and len(pdu) >= 6:  # Write Multiple Registers
            start, count, byte_cnt = struct.unpack(">HHB", pdu[1:6])
            if byte_cnt != count * 2 or len(pdu) != 6 + byte_cnt:
                return bytes([fc | 0x80, 0x03])
            for i in range(count):
                val = struct.unpack(">H", pdu[6 + 2 * i : 8 + 2 * i])[0]
                exc = self._write_holding_reg(start + i, val)
                if exc is not None:
                    return bytes([fc | 0x80, exc])
            return struct.pack(">BHH", fc, start, count)

        return bytes([fc | 0x80, 0x01])

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while True:
                try:
                    mbap = await reader.readexactly(7)
                except asyncio.IncompleteReadError:
                    break
                tx_id, proto_id, length, unit_id = struct.unpack(">HHHB", mbap)
                if proto_id != 0 or length < 2 or length > 260:
                    break
                pdu = await reader.readexactly(length - 1)
                self.stats.frames_rx += 1
                self.stats.bytes_rx += 7 + len(pdu)
                resp_pdu = self._process_pdu(pdu)
                if resp_pdu[0] & 0x80:
                    self.stats.exceptions += 1
                resp = struct.pack(">HHHB", tx_id, 0, len(resp_pdu) + 1, unit_id) + resp_pdu
                writer.write(resp)
                await writer.drain()
                self.stats.frames_tx += 1
                self.stats.bytes_tx += len(resp)
        except Exception:
            pass
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()


class ModbusTcpError(OSError):
    """Raised when Modbus TCP server replies with an exception PDU."""

    def __init__(self, function_code: int, exception_code: int) -> None:
        self.function_code = function_code
        self.exception_code = exception_code
        super().__init__(f"Modbus exception fc=0x{function_code:02x} code=0x{exception_code:02x}")


class ModbusTcpClient:
    """Async Modbus TCP client speaking binary MBAP frames over TCP sockets."""

    def __init__(self, host: str, port: int, *, unit_id: int = 1, timeout_s: float = 2.0) -> None:
        self.host = host
        self.port = port
        self.unit_id = unit_id
        self.timeout_s = timeout_s
        self._lock = asyncio.Lock()
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._tx_id = 0
        self.frames = 0
        self.bytes_tx = 0
        self.bytes_rx = 0

    async def connect(self) -> None:
        if self._writer is not None:
            return
        self._reader, self._writer = await asyncio.open_connection(self.host, self.port)

    async def close(self) -> None:
        if self._writer is not None:
            self._writer.close()
            with contextlib.suppress(Exception):
                await self._writer.wait_closed()
        self._reader = None
        self._writer = None

    async def _request(self, pdu: bytes) -> bytes:
        async with self._lock:
            if self._writer is None or self._reader is None:
                await self.connect()
            assert self._writer is not None and self._reader is not None
            self._tx_id = (self._tx_id + 1) & 0xFFFF or 1
            req = struct.pack(">HHHB", self._tx_id, 0, len(pdu) + 1, self.unit_id) + pdu
            self._writer.write(req)
            await self._writer.drain()
            self.bytes_tx += len(req)
            mbap = await asyncio.wait_for(self._reader.readexactly(7), timeout=self.timeout_s)
            rx_tx, proto_id, length, _rx_unit = struct.unpack(">HHHB", mbap)
            if proto_id != 0 or rx_tx != self._tx_id:
                raise OSError("Modbus TCP MBAP mismatch")
            resp_pdu = await asyncio.wait_for(self._reader.readexactly(length - 1), timeout=self.timeout_s)
            self.bytes_rx += 7 + len(resp_pdu)
            self.frames += 1
            if resp_pdu[0] & 0x80:
                raise ModbusTcpError(resp_pdu[0] & 0x7F, resp_pdu[1])
            return resp_pdu

    async def read_input_registers(self, start: int, count: int) -> list[int]:
        resp = await self._request(struct.pack(">BHH", 0x04, start, count))
        return [struct.unpack(">H", resp[2 + 2 * i : 4 + 2 * i])[0] for i in range(count)]

    async def read_holding_registers(self, start: int, count: int) -> list[int]:
        resp = await self._request(struct.pack(">BHH", 0x03, start, count))
        return [struct.unpack(">H", resp[2 + 2 * i : 4 + 2 * i])[0] for i in range(count)]

    async def write_register(self, addr: int, value: int) -> None:
        await self._request(struct.pack(">BHH", 0x06, addr, value & 0xFFFF))

    async def write_coil(self, addr: int, state: bool) -> None:
        await self._request(struct.pack(">BHH", 0x05, addr, 0xFF00 if state else 0x0000))


class InterlockFaultError(RuntimeError):
    """Raised when a physical laser firing is blocked by hardware interlock lines."""


@dataclass
class LaserTrimDutPhysics:
    """Thick-film resistor DUT physics with Gaussian laser ablation + TCR thermal coupling."""

    initial_ohm: float = 860.0
    target_ohm: float = 1000.0
    tolerance_pct: float = 1.0
    best_z_um: float = 42.0
    dof_um: float = 60.0
    alpha_tcr: float = 1.2e-4
    ambient_c: float = 23.0
    seed: int = 8821

    base_ohm: float = field(init=False)
    dut_temp_c: float = field(init=False)
    total_energy_mj: float = 0.0
    pulses_fired: int = 0
    blocked_attempts: int = 0
    kerf_length_um: float = 0.0
    pulse_log: list[dict[str, float]] = field(default_factory=list)
    _last_t: float = field(default_factory=time.monotonic, init=False)
    _rng: random.Random = field(init=False)

    def __post_init__(self) -> None:
        self.base_ohm = self.initial_ohm
        self.dut_temp_c = self.ambient_c
        self._rng = random.Random(self.seed)

    def _cool_step(self) -> None:
        now = time.monotonic()
        dt = max(0.0, min(5.0, now - self._last_t))
        self._last_t = now
        self.dut_temp_c = self.ambient_c + (self.dut_temp_c - self.ambient_c) * math.exp(-dt / 1.5)

    def true_resistance_ohm(self) -> float:
        self._cool_step()
        return self.base_ohm * (1.0 + self.alpha_tcr * (self.dut_temp_c - self.ambient_c))

    def measure_resistance_noisy(self) -> float:
        return self.true_resistance_ohm() + self._rng.gauss(0.0, 0.03)

    def fire_pulse(
        self,
        *,
        energy_mj: float,
        stage_z_um: float,
        safe_interlock: bool,
    ) -> dict[str, Any]:
        self._cool_step()
        if not safe_interlock:
            self.blocked_attempts += 1
            raise InterlockFaultError("Hardware safety interlock relay open (MCP23017)")
        if not (0.2 <= energy_mj <= 40.0):
            raise ValueError(f"Pulse energy {energy_mj} mJ outside safe hardware bounds [0.2, 40.0]")

        eff = math.exp(-0.5 * ((stage_z_um - self.best_z_um) / self.dof_um) ** 2)
        # Focus coupling stays bounded [0.22..1.0] if defocused so even standalone runs progress smoothly,
        # while focused runs near best_z_um achieve peak efficiency.
        coupling = max(0.22, eff)
        # Ablation removes conductor width -> strictly positive delta_R (irreversible!)
        k_ohm_per_mj = 5.6
        delta_r = k_ohm_per_mj * energy_mj * coupling * ((self.base_ohm / self.initial_ohm) ** 0.3)
        self.base_ohm += delta_r
        self.kerf_length_um += energy_mj * coupling * 4.2
        self.dut_temp_c += 0.25 * energy_mj
        self.total_energy_mj += energy_mj
        self.pulses_fired += 1

        entry = {
            "pulse_index": float(self.pulses_fired),
            "energy_mj": round(energy_mj, 3),
            "coupling": round(coupling, 4),
            "delta_ohm": round(delta_r, 3),
            "post_ohm": round(self.true_resistance_ohm(), 3),
        }
        self.pulse_log.append(entry)
        return entry


class ScpiSmuServer:
    """Async TCP IEEE-488.2 / SCPI Source-Measure Unit server wired to :class:`LaserTrimDutPhysics`."""

    def __init__(
        self,
        dut: LaserTrimDutPhysics,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
    ) -> None:
        self.dut = dut
        self.host = host
        self.port = port
        self.output_on = False
        self.source_func = "VOLT"
        self.source_volt = 1.0
        self.curr_limit_a = 0.05
        self.err_queue: collections.deque[str] = collections.deque(maxlen=16)
        self.commands_rx = 0
        self.bytes_rx = 0
        self.bytes_tx = 0
        self.scpi_errors = 0
        self._server: asyncio.AbstractServer | None = None
        self._client_tasks: set[asyncio.Task[None]] = set()

    def _track_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.create_task(self._handle_client(reader, writer))
        self._client_tasks.add(task)
        task.add_done_callback(self._client_tasks.discard)

    async def start(self) -> int:
        self._server = await asyncio.start_server(self._track_client, self.host, self.port)
        self.port = int(self._server.sockets[0].getsockname()[1])
        return self.port

    async def close(self) -> None:
        for task in list(self._client_tasks):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self._client_tasks.clear()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    def _push_err(self, msg: str) -> None:
        self.scpi_errors += 1
        self.err_queue.append(msg)

    def _measure_vi_r(self) -> tuple[float, float, float]:
        r_true = self.dut.measure_resistance_noisy()
        if not self.output_on:
            return 0.0, 0.0, r_true
        i_ideal = self.source_volt / max(1e-3, r_true)
        if abs(i_ideal) > self.curr_limit_a:
            i_meas = math.copysign(self.curr_limit_a, i_ideal)
            v_meas = i_meas * r_true
        else:
            i_meas = i_ideal
            v_meas = self.source_volt
        return v_meas, i_meas, v_meas / i_meas if abs(i_meas) > 1e-12 else r_true

    def handle_line(self, line: str) -> str | None:
        self.commands_rx += 1
        cmd = line.strip()
        if not cmd:
            return None
        upper = cmd.upper()
        if upper == "*IDN?":
            return "BUD-INSTRUMENTS,SMU-2450-SIM,SN004219,1.4.2"
        if upper == "*RST":
            self.output_on = False
            self.source_func = "VOLT"
            self.source_volt = 1.0
            self.curr_limit_a = 0.05
            self.err_queue.clear()
            return None
        if upper == "*OPC?":
            return "1"
        if upper == "SYST:ERR?":
            return self.err_queue.popleft() if self.err_queue else '0,"No error"'
        if upper in {"OUTP?", "OUTP:STAT?"}:
            return "1" if self.output_on else "0"
        if upper.startswith("OUTP"):
            parts = upper.split(None, 1)
            if len(parts) == 2 and parts[1] in {"ON", "1"}:
                self.output_on = True
                return None
            if len(parts) == 2 and parts[1] in {"OFF", "0"}:
                self.output_on = False
                return None
            self._push_err('-102,"Syntax error"')
            return None
        if upper == "SOUR:VOLT?":
            return f"{self.source_volt:.6g}"
        if upper.startswith("SOUR:VOLT "):
            try:
                v = float(cmd.split(None, 1)[1])
                if not (-40.0 <= v <= 40.0):
                    self._push_err('-222,"Data out of range"')
                else:
                    self.source_volt = v
            except ValueError:
                self._push_err('-104,"Data type error"')
            return None
        if upper == "SOUR:CURR:LIM?":
            return f"{self.curr_limit_a:.6g}"
        if upper.startswith("SOUR:CURR:LIM "):
            try:
                cur = float(cmd.split(None, 1)[1])
                if not (1e-6 <= cur <= 1.0):
                    self._push_err('-222,"Data out of range"')
                else:
                    self.curr_limit_a = cur
            except ValueError:
                self._push_err('-104,"Data type error"')
            return None
        if upper in {"MEAS:RES?", "SENS:RES?", "READ?"}:
            _, _, r = self._measure_vi_r()
            return f"{r:.6f}"
        if upper == "MEAS:CURR?":
            _, i, _ = self._measure_vi_r()
            return f"{i:.9f}"
        if upper == "MEAS:VOLT?":
            v, _, _ = self._measure_vi_r()
            return f"{v:.6f}"
        self._push_err('-113,"Undefined header"')
        return None

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while True:
                raw = await reader.readline()
                if not raw:
                    break
                self.bytes_rx += len(raw)
                reply = self.handle_line(raw.decode("ascii", errors="replace"))
                if reply is not None:
                    wire = (reply + "\n").encode("ascii")
                    writer.write(wire)
                    await writer.drain()
                    self.bytes_tx += len(wire)
        except Exception:
            pass
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
