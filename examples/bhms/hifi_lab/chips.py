"""Silicon-level I2C chip emulators (SHT31, INA219, BMP280, MCP23017) & CANopen CiA 402 stage."""

from __future__ import annotations

import asyncio
import math
import random
import struct
import time
from dataclasses import dataclass, field
from typing import Protocol


def crc8_sensirion(data: bytes) -> int:
    """Sensirion CRC-8 (polynomial 0x31, init 0xFF, no final XOR)."""
    crc = 0xFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 0x80:
                crc = ((crc << 1) ^ 0x31) & 0xFF
            else:
                crc = (crc << 1) & 0xFF
    return crc


class I2CChip(Protocol):
    address: int

    def read_reg(self, reg: int, length: int) -> bytes: ...
    def write_reg(self, reg: int, data: bytes) -> None: ...


class SHT31Chip:
    """Sensirion SHT31 I2C temperature & humidity sensor (0x44) with real CRC-8."""

    def __init__(
        self,
        address: int = 0x44,
        *,
        temp_c: float = 23.0,
        rh_pct: float = 45.0,
        seed: int = 3101,
        noisy: bool = True,
    ) -> None:
        self.address = address
        self.temp_c = temp_c
        self.rh_pct = rh_pct
        self._rng = random.Random(seed)
        self._noisy = noisy
        self.last_cmd = 0x2400

    def set_environment(self, *, temp_c: float | None = None, rh_pct: float | None = None) -> None:
        if temp_c is not None:
            self.temp_c = temp_c
        if rh_pct is not None:
            self.rh_pct = max(0.0, min(100.0, rh_pct))

    def _encoded_measurement(self) -> bytes:
        t = self.temp_c + (self._rng.gauss(0.0, 0.015) if self._noisy else 0.0)
        rh = self.rh_pct + (self._rng.gauss(0.0, 0.12) if self._noisy else 0.0)
        rh = max(0.0, min(100.0, rh))
        raw_t = max(0, min(65535, round(65535.0 * (t + 45.0) / 175.0)))
        raw_rh = max(0, min(65535, round(65535.0 * rh / 100.0)))
        tb = raw_t.to_bytes(2, "big")
        rb = raw_rh.to_bytes(2, "big")
        return tb + bytes([crc8_sensirion(tb)]) + rb + bytes([crc8_sensirion(rb)])

    def read_reg(self, reg: int, length: int) -> bytes:
        frame = self._encoded_measurement()
        if length > len(frame):
            raise OSError(f"SHT31 read length {length} exceeds 6-byte frame")
        return frame[:length]

    def write_reg(self, reg: int, data: bytes) -> None:
        if reg == 0x24 and len(data) >= 1:
            self.last_cmd = (reg << 8) | data[0]
        elif reg in (0x30, 0x2C):
            self.last_cmd = (reg << 8) | (data[0] if data else 0)
        else:
            raise OSError(f"SHT31 NACK on unknown command reg=0x{reg:02x}")

    @staticmethod
    def decode_frame(frame: bytes) -> tuple[float, float]:
        """Validate both CRC-8 bytes and decode (temp_c, rh_pct)."""
        if len(frame) != 6:
            raise ValueError(f"Expected 6-byte SHT31 frame, got {len(frame)}")
        if crc8_sensirion(frame[0:2]) != frame[2]:
            raise ValueError("SHT31 temperature CRC-8 mismatch")
        if crc8_sensirion(frame[3:5]) != frame[5]:
            raise ValueError("SHT31 humidity CRC-8 mismatch")
        raw_t = int.from_bytes(frame[0:2], "big")
        raw_rh = int.from_bytes(frame[3:5], "big")
        return (-45.0 + 175.0 * raw_t / 65535.0, 100.0 * raw_rh / 65535.0)


class INA219Chip:
    """Texas Instruments INA219 bidirectional I2C current/power monitor (0x40)."""

    def __init__(
        self,
        address: int = 0x40,
        *,
        bus_v: float = 24.0,
        current_a: float = 0.25,
        shunt_ohm: float = 0.1,
    ) -> None:
        self.address = address
        self.bus_v = bus_v
        self.current_a = current_a
        self.shunt_ohm = shunt_ohm
        self.config_reg = 0x399F
        self.calib_reg = 0x1000  # 100 uA/LSB calibration -> current_lsb=0.1mA or 1mA scale

    def set_load(self, *, bus_v: float | None = None, current_a: float | None = None) -> None:
        if bus_v is not None:
            self.bus_v = max(0.0, bus_v)
        if current_a is not None:
            self.current_a = current_a

    def read_reg(self, reg: int, length: int) -> bytes:
        if length != 2:
            raise OSError(f"INA219 registers are 16-bit (requested {length})")
        if reg == 0x00:
            val = self.config_reg
        elif reg == 0x01:
            # Shunt voltage: 10 uV/LSB signed int16
            v_shunt_uv = self.current_a * self.shunt_ohm * 1e6
            raw = max(-32768, min(32767, round(v_shunt_uv / 10.0)))
            return struct.pack(">h", raw)
        elif reg == 0x02:
            # Bus voltage in bits [15:3], 4 mV/LSB, bit 1 = CNVR
            mv = round(self.bus_v * 1000.0)
            steps = max(0, min(0x1FFF, mv // 4))
            val = (steps << 3) | 0x02
        elif reg == 0x03:
            # Power register: 20 mW/LSB when current LSB = 1 mA
            mw = abs(self.bus_v * self.current_a) * 1000.0
            val = max(0, min(0xFFFF, round(mw / 20.0)))
        elif reg == 0x04:
            # Current register: 1 mA/LSB signed int16
            raw = max(-32768, min(32767, round(self.current_a * 1000.0)))
            return struct.pack(">h", raw)
        elif reg == 0x05:
            val = self.calib_reg
        else:
            raise OSError(f"INA219 unknown reg 0x{reg:02x}")
        return struct.pack(">H", val)

    def write_reg(self, reg: int, data: bytes) -> None:
        if len(data) != 2:
            raise OSError("INA219 requires 2-byte register write")
        val = int.from_bytes(data, "big")
        if reg == 0x00:
            self.config_reg = val
        elif reg == 0x05:
            self.calib_reg = val
        else:
            raise OSError(f"INA219 reg 0x{reg:02x} is read-only")


class BMP280Chip:
    """Bosch BMP280 barometric pressure & temperature chip (0x76) with NVM trimming + 20-bit ADC."""

    # Typical Bosch factory trimming constants
    DIG_T = (27504, 26435, -1000)
    DIG_P = (36477, -10685, 3024, 2855, 140, -7, 15500, -14600, 6000)

    def __init__(
        self,
        address: int = 0x76,
        *,
        pressure_pa: float = 101_325.0,
        temp_c: float = 23.0,
    ) -> None:
        self.address = address
        self.pressure_pa = pressure_pa
        self.temp_c = temp_c
        self.ctrl_meas = 0x27
        self.config = 0x00
        self._calib_bytes = struct.pack(
            "<HhhHhhhhhhhh",
            self.DIG_T[0],
            self.DIG_T[1],
            self.DIG_T[2],
            self.DIG_P[0],
            self.DIG_P[1],
            self.DIG_P[2],
            self.DIG_P[3],
            self.DIG_P[4],
            self.DIG_P[5],
            self.DIG_P[6],
            self.DIG_P[7],
            self.DIG_P[8],
        )

    def set_state(self, *, pressure_pa: float | None = None, temp_c: float | None = None) -> None:
        if pressure_pa is not None:
            self.pressure_pa = max(30_000.0, min(400_000.0, pressure_pa))
        if temp_c is not None:
            self.temp_c = max(-40.0, min(85.0, temp_c))

    @classmethod
    def compensate(cls, adc_p: int, adc_t: int, calib: bytes) -> tuple[float, float]:
        """Exact Bosch datasheet floating-point compensation returning (pressure_pa, temp_c)."""
        t1, t2, t3, p1, p2, p3, p4, p5, p6, p7, p8, p9 = struct.unpack("<HhhHhhhhhhhh", calib)
        var1 = (adc_t / 16384.0 - t1 / 1024.0) * t2
        var2 = ((adc_t / 131072.0 - t1 / 8192.0) ** 2) * t3
        t_fine = var1 + var2
        temp = t_fine / 5120.0

        v1 = t_fine / 2.0 - 64000.0
        v2 = v1 * v1 * p6 / 32768.0
        v2 = v2 + v1 * p5 * 2.0
        v2 = v2 / 4.0 + p4 * 65536.0
        v1 = (p3 * v1 * v1 / 524288.0 + p2 * v1) / 524288.0
        v1 = (1.0 + v1 / 32768.0) * p1
        if v1 == 0.0:
            return 0.0, temp
        p = 1048576.0 - adc_p
        p = (p - v2 / 4096.0) * 6250.0 / v1
        v1 = p9 * p * p / 2147483648.0
        v2 = p * p8 / 32768.0
        press = p + (v1 + v2 + p7) / 16.0
        return press, temp

    def _solve_adc_t(self) -> int:
        # Invert Bosch T curve via 2 Newton steps around initial linear guess
        t1, t2, t3 = self.DIG_T
        adc = round((self.temp_c * 5120.0 / max(1, t2) + t1 / 1024.0) * 16384.0)
        for _ in range(4):
            var1 = (adc / 16384.0 - t1 / 1024.0) * t2
            var2 = ((adc / 131072.0 - t1 / 8192.0) ** 2) * t3
            err = (var1 + var2) / 5120.0 - self.temp_c
            adc -= round(err * 5120.0 * 16384.0 / t2)
        return max(0, min(0xFFFFF, adc))

    def _solve_adc_p(self, adc_t: int) -> int:
        # Closed-form Newton inversion of Bosch pressure compensation
        lo, hi = 0, 0xFFFFF
        target = self.pressure_pa
        # In BMP280, higher ADC count corresponds to lower pressure -> invert monotonicity
        for _ in range(24):
            mid = (lo + hi) // 2
            p_mid, _ = self.compensate(mid, adc_t, self._calib_bytes)
            if p_mid > target:
                lo = mid + 1
            else:
                hi = mid
        return (lo + hi) // 2

    def read_reg(self, reg: int, length: int) -> bytes:
        if reg == 0xD0:
            return b"\x58"[:length]
        if reg == 0x88:
            if length > len(self._calib_bytes):
                raise OSError("BMP280 calibration read overflow")
            return self._calib_bytes[:length]
        if reg == 0xF4:
            return bytes([self.ctrl_meas])[:length]
        if reg == 0xF7:
            if length != 6:
                raise OSError("BMP280 burst read expects 6 bytes from 0xF7")
            adc_t = self._solve_adc_t()
            adc_p = self._solve_adc_p(adc_t)
            return bytes([
                (adc_p >> 12) & 0xFF,
                (adc_p >> 4) & 0xFF,
                (adc_p & 0x0F) << 4,
                (adc_t >> 12) & 0xFF,
                (adc_t >> 4) & 0xFF,
                (adc_t & 0x0F) << 4,
            ])
        raise OSError(f"BMP280 NACK on reg 0x{reg:02x}")

    def write_reg(self, reg: int, data: bytes) -> None:
        if len(data) != 1:
            raise OSError("BMP280 single-byte register write required")
        if reg == 0xF4:
            self.ctrl_meas = data[0]
        elif reg == 0xF5:
            self.config = data[0]
        elif reg == 0xE0 and data[0] == 0xB6:
            self.ctrl_meas = 0x00
            self.config = 0x00
        else:
            raise OSError(f"BMP280 read-only/unknown reg 0x{reg:02x}")


class MCP23017Chip:
    """Microchip MCP23017 16-bit I2C GPIO expander (0x20) carrying live interlock lines."""

    IODIRA = 0x00
    IODIRB = 0x01
    GPPUA = 0x0C
    GPPUB = 0x0D
    GPIOA = 0x12
    GPIOB = 0x13
    OLATA = 0x14
    OLATB = 0x15

    # GPIOA bit masks (inputs: physical interlock loop)
    BIT_DOOR_CLOSED = 1 << 0
    BIT_KEYSWITCH_ARMED = 1 << 1
    BIT_LEAK_FAULT = 1 << 2
    BIT_ESTOP_HEALTHY = 1 << 3
    BIT_EXTRACTOR_OK = 1 << 4

    # OLATB bit masks (outputs: safety relays)
    OUT_LASER_SHUTTER = 1 << 0
    OUT_PUMP_VALVE = 1 << 1

    def __init__(self, address: int = 0x20) -> None:
        self.address = address
        self.regs = {
            self.IODIRA: 0xFF,  # Port A all inputs
            self.IODIRB: 0x00,  # Port B all outputs
            self.GPPUA: 0xFF,
            self.GPPUB: 0x00,
            self.GPIOA: (
                self.BIT_DOOR_CLOSED
                | self.BIT_KEYSWITCH_ARMED
                | self.BIT_ESTOP_HEALTHY
                | self.BIT_EXTRACTOR_OK
            ),
            self.GPIOB: 0x00,
            self.OLATA: 0x00,
            self.OLATB: 0x00,
        }

    def set_interlock(
        self,
        *,
        door_closed: bool | None = None,
        keyswitch_armed: bool | None = None,
        leak_detected: bool | None = None,
        estop_healthy: bool | None = None,
        extractor_ok: bool | None = None,
    ) -> None:
        val = self.regs[self.GPIOA]
        pairs = (
            (door_closed, self.BIT_DOOR_CLOSED),
            (keyswitch_armed, self.BIT_KEYSWITCH_ARMED),
            (leak_detected, self.BIT_LEAK_FAULT),
            (estop_healthy, self.BIT_ESTOP_HEALTHY),
            (extractor_ok, self.BIT_EXTRACTOR_OK),
        )
        for flag, mask in pairs:
            if flag is True:
                val |= mask
            elif flag is False:
                val &= ~mask
        self.regs[self.GPIOA] = val

    def is_safe_for_laser(self) -> bool:
        a = self.regs[self.GPIOA]
        return bool(
            (a & self.BIT_DOOR_CLOSED)
            and (a & self.BIT_KEYSWITCH_ARMED)
            and not (a & self.BIT_LEAK_FAULT)
            and (a & self.BIT_ESTOP_HEALTHY)
            and (a & self.BIT_EXTRACTOR_OK)
        )

    def read_reg(self, reg: int, length: int) -> bytes:
        if length != 1 or reg not in self.regs:
            raise OSError(f"MCP23017 NACK read reg=0x{reg:02x} len={length}")
        if reg == self.GPIOB:
            return bytes([self.regs[self.OLATB]])
        return bytes([self.regs[reg]])

    def write_reg(self, reg: int, data: bytes) -> None:
        if len(data) != 1 or reg not in self.regs:
            raise OSError(f"MCP23017 NACK write reg=0x{reg:02x}")
        val = data[0] & 0xFF
        if reg == self.OLATB or reg == self.GPIOB:
            self.regs[self.OLATB] = val
            self.regs[self.GPIOB] = val
        else:
            self.regs[reg] = val


@dataclass
class VirtualI2CBus:
    """Serialized I2C bus emulator enforcing bus mutex, wire timing, and byte counters."""

    bus_name: str = "i2c-1"
    chips: dict[int, I2CChip] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    transactions: int = 0
    tx_bytes: int = 0
    rx_bytes: int = 0
    nacks: int = 0
    max_concurrency: int = 0
    _active: int = 0

    def attach(self, chip: I2CChip) -> None:
        self.chips[chip.address] = chip

    def make_backend(self):
        async def backend(op: str, address: int, register: int, payload: bytes) -> bytes | None:
            self._active += 1
            if self._active > self.max_concurrency:
                self.max_concurrency = self._active
            try:
                if self._active > 1:
                    raise OSError(f"I2C bus collision on {self.bus_name} (concurrency={self._active})")
                await asyncio.sleep(0.0002)
                self.transactions += 1
                chip = self.chips.get(address)
                if chip is None:
                    self.nacks += 1
                    raise OSError(f"I2C NACK: no device at 0x{address:02x}")
                try:
                    if op == "read":
                        length = payload[0]
                        self.tx_bytes += 2
                        out = chip.read_reg(register, length)
                        self.rx_bytes += len(out)
                        return out
                    if op == "write":
                        self.tx_bytes += 2 + len(payload)
                        chip.write_reg(register, payload)
                        return None
                    raise OSError(f"Unsupported I2C op {op}")
                except OSError:
                    self.nacks += 1
                    raise
            finally:
                self._active -= 1

        return backend

    def stats(self) -> dict[str, int]:
        return {
            "transactions": self.transactions,
            "tx_bytes": self.tx_bytes,
            "rx_bytes": self.rx_bytes,
            "nacks": self.nacks,
            "max_concurrency": self.max_concurrency,
        }


class CANopenStageNode:
    """CiA 301 / CiA 402 CANopen 3-axis stage controller with trapezoidal kinematics."""

    # Limits in 0.1 um encoder counts
    XY_MIN, XY_MAX = -50_000, 50_000   # ±5000 um
    Z_MIN, Z_MAX = -10_000, 10_000     # ±1000 um

    def __init__(self, node_id: int = 3, *, speed_um_s: float = 600.0, accel_um_s2: float = 2400.0) -> None:
        self.node_id = node_id
        self.sdo_frames = 0
        self.sdo_errors = 0
        self.pos_counts = [0.0, 0.0, 0.0]     # x, y, z in 0.1 um counts
        self.vel_counts_s = [0.0, 0.0, 0.0]
        self.target_counts = [0, 0, 0]
        self.od: dict[tuple[int, int], int] = {
            (0x1000, 0): 0x00020192,  # CiA 402 device profile
            (0x6040, 0): 0x000F,      # Controlword (Operation enabled)
            (0x6041, 0): 0x0637,      # Statusword (OpEnabled + TargetReached)
            (0x6060, 0): 1,           # Profile Position mode
            (0x607A, 0): 0,           # Target X (0.1 um)
            (0x607B, 0): 0,           # Target Y (0.1 um)
            (0x607C, 0): 0,           # Target Z (0.1 um)
            (0x6081, 0): round(speed_um_s * 10),     # Profile velocity (0.1 um/s)
            (0x6083, 0): round(accel_um_s2 * 10),    # Profile accel (0.1 um/s^2)
        }
        self._last_t = time.monotonic()

    @staticmethod
    def _to_i32(val: int) -> int:
        return struct.unpack("<i", struct.pack("<I", val & 0xFFFFFFFF))[0]

    def _advance(self) -> None:
        now = time.monotonic()
        dt = max(0.0, min(0.5, now - self._last_t))
        self._last_t = now
        if not (self.od[(0x6040, 0)] & 0x000F) == 0x000F or (self.od[(0x6040, 0)] & 0x0100):
            self.vel_counts_s = [0.0, 0.0, 0.0]
            return
        vmax = max(100.0, float(self.od[(0x6081, 0)]))
        amax = max(500.0, float(self.od[(0x6083, 0)]))
        if dt == 0.0:
            return
        # Sub-step trapezoidal motion cleanly
        steps = max(1, math.ceil(dt / 0.01))
        h = dt / steps
        for _ in range(steps):
            for ax in range(3):
                err = self.target_counts[ax] - self.pos_counts[ax]
                if abs(err) < 0.25 and abs(self.vel_counts_s[ax]) < 5.0:
                    self.pos_counts[ax] = float(self.target_counts[ax])
                    self.vel_counts_s[ax] = 0.0
                    continue
                stop_dist = (self.vel_counts_s[ax] ** 2) / (2.0 * amax)
                direction = 1.0 if err > 0 else -1.0
                if abs(err) <= stop_dist and (self.vel_counts_s[ax] * direction > 0):
                    # Decelerate
                    dv = amax * h
                    if abs(self.vel_counts_s[ax]) <= dv:
                        self.vel_counts_s[ax] = 0.0
                    else:
                        self.vel_counts_s[ax] -= math.copysign(dv, self.vel_counts_s[ax])
                else:
                    self.vel_counts_s[ax] += direction * amax * h
                    if abs(self.vel_counts_s[ax]) > vmax:
                        self.vel_counts_s[ax] = math.copysign(vmax, self.vel_counts_s[ax])
                next_pos = self.pos_counts[ax] + self.vel_counts_s[ax] * h
                if (self.target_counts[ax] - next_pos) * err <= 0:
                    self.pos_counts[ax] = float(self.target_counts[ax])
                    self.vel_counts_s[ax] = 0.0
                else:
                    self.pos_counts[ax] = next_pos

        reached = all(abs(self.target_counts[i] - self.pos_counts[i]) < 0.5 and self.vel_counts_s[i] == 0
                      for i in range(3))
        base_status = 0x0237  # OpEnabled + VoltageEnabled
        self.od[(0x6041, 0)] = base_status | (0x0400 if reached else 0x0000)

    def step_immediate(self) -> None:
        """Advance internal kinematics immediately to target (useful for synchronous jumps)."""
        for ax in range(3):
            self.pos_counts[ax] = float(self.target_counts[ax])
            self.vel_counts_s[ax] = 0.0
        self.od[(0x6041, 0)] = 0x0637

    def position_um(self) -> tuple[float, float, float]:
        self._advance()
        return (self.pos_counts[0] / 10.0, self.pos_counts[1] / 10.0, self.pos_counts[2] / 10.0)

    async def exchange(self, cob_id: int, data: bytes) -> tuple[int, bytes]:
        """Process a raw 8-byte CANopen SDO frame (0x600+node_id -> 0x580+node_id)."""
        await asyncio.sleep(0.0001)
        self._advance()
        self.sdo_frames += 1
        if cob_id != 0x600 + self.node_id or len(data) != 8:
            self.sdo_errors += 1
            raise OSError(f"Invalid CANopen frame cob=0x{cob_id:03x}")

        cmd = data[0]
        index = data[1] | (data[2] << 8)
        subindex = data[3]
        tx_cob = 0x580 + self.node_id

        if cmd == 0x40:  # SDO Upload (read)
            if (index, subindex) == (0x6064, 0):
                val = round(self.pos_counts[0]) & 0xFFFFFFFF
            elif (index, subindex) == (0x6065, 0):
                val = round(self.pos_counts[1]) & 0xFFFFFFFF
            elif (index, subindex) == (0x6066, 0):
                val = round(self.pos_counts[2]) & 0xFFFFFFFF
            elif (index, subindex) in self.od:
                val = self.od[(index, subindex)] & 0xFFFFFFFF
            else:
                self.sdo_errors += 1
                return tx_cob, struct.pack("<BHBI", 0x80, index, subindex, 0x06020000)
            return tx_cob, struct.pack("<BHBI", 0x43, index, subindex, val)

        if cmd == 0x23:  # SDO Download 4-byte (write)
            raw_u32 = struct.unpack("<I", data[4:8])[0]
            signed = self._to_i32(raw_u32)
            if (index, subindex) == (0x607A, 0):
                if not (self.XY_MIN <= signed <= self.XY_MAX):
                    self.sdo_errors += 1
                    return tx_cob, struct.pack("<BHBI", 0x80, index, subindex, 0x06090030)
                self.target_counts[0] = signed
                self.od[(0x607A, 0)] = raw_u32
            elif (index, subindex) == (0x607B, 0):
                if not (self.XY_MIN <= signed <= self.XY_MAX):
                    self.sdo_errors += 1
                    return tx_cob, struct.pack("<BHBI", 0x80, index, subindex, 0x06090030)
                self.target_counts[1] = signed
                self.od[(0x607B, 0)] = raw_u32
            elif (index, subindex) == (0x607C, 0):
                if not (self.Z_MIN <= signed <= self.Z_MAX):
                    self.sdo_errors += 1
                    return tx_cob, struct.pack("<BHBI", 0x80, index, subindex, 0x06090030)
                self.target_counts[2] = signed
                self.od[(0x607C, 0)] = raw_u32
            elif (index, subindex) in self.od:
                self.od[(index, subindex)] = raw_u32
                if index == 0x6040 and (raw_u32 & 0x0100):
                    self.vel_counts_s = [0.0, 0.0, 0.0]
            else:
                self.sdo_errors += 1
                return tx_cob, struct.pack("<BHBI", 0x80, index, subindex, 0x06020000)
            self._advance()
            return tx_cob, struct.pack("<BHBI", 0x60, index, subindex, 0)

        self.sdo_errors += 1
        return tx_cob, struct.pack("<BHBI", 0x80, index, subindex, 0x05040001)
