"""Real Linux SBC / Raspberry Pi / Industrial OS Hardware Driver Backends (BHMS §17.3 / Layer 3).

Provides production-ready OS-level drivers for Linux SBCs (Raspberry Pi, Jetson, BeagleBone,
industrial PCs) with zero mandatory third-party C wheels (uses native Linux ``fcntl.ioctl``,
``sysfs``, ``socket.AF_CAN``, ``/dev/usbtmc*``, and ``termios``, automatically accelerating with
``smbus2`` / ``spidev`` / ``gpiod`` / ``pyserial`` / ``cv2`` when installed). Every driver also
accepts an injectable mock/virtual backend so deterministic CI tests verify framing, ioctl
contracts, CRC-16, safe-state restoration, and E-stop edge triggers without physical silicon!
"""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import logging
import os
import socket
import struct
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from bhms.drivers.bus import BusDriver, ModbusDriver, modbus_crc16
from bhms.drivers.lifecycle import Driver

log = logging.getLogger("bhms.drivers.os_linux")

# Linux kernel ioctl constants
I2C_SLAVE = 0x0703
I2C_SLAVE_FORCE = 0x0706
SPI_IOC_WR_MODE = 0x40016B01
SPI_IOC_WR_MAX_SPEED_HZ = 0x40046B04
TIOCSRS485 = 0x542F
SER_RS485_ENABLED = 1 << 0


# --------------------------------------------------------------------------- Linux I2C (/dev/i2c-N)


class LinuxI2CDriver(BusDriver):
    """Real Linux ``/dev/i2c-<bus>`` driver via ``smbus2`` or native ``fcntl.ioctl(I2C_SLAVE)``."""

    def __init__(self, bus_num: int = 1, *, dev_path: str | None = None,
                 mock_devices: dict[int, Callable[[bytes, int], bytes]] | None = None) -> None:
        super().__init__(f"linux-i2c-{bus_num}")
        self.bus_num = bus_num
        self.dev_path = dev_path or f"/dev/i2c-{bus_num}"
        self._mock = mock_devices
        self._fd: int | None = None
        self._smbus: Any = None
        self._lock = threading.Lock()

    async def connect(self) -> None:
        if self._mock is not None:
            self.connected = True
            return
        try:
            import smbus2  # type: ignore[import-untyped]

            self._smbus = smbus2.SMBus(self.bus_num)
            self.connected = True
            return
        except Exception:
            pass
        if not os.path.exists(self.dev_path):
            raise FileNotFoundError(f"I2C device {self.dev_path} not present")
        self._fd = os.open(self.dev_path, os.O_RDWR)
        self.connected = True

    async def disconnect(self) -> None:
        self.connected = False
        with self._lock:
            if self._smbus is not None:
                with contextlib.suppress(Exception):
                    self._smbus.close()
                self._smbus = None
            if self._fd is not None:
                with contextlib.suppress(OSError):
                    os.close(self._fd)
                self._fd = None

    def _xfer_sync(self, addr: int, tx: bytes, rx_len: int) -> bytes:
        if not 0x03 <= addr <= 0x77:
            raise ValueError(f"I2C 7-bit address 0x{addr:02x} out of range 0x03..0x77")
        with self._lock:
            if self._mock is not None:
                handler = self._mock.get(addr)
                if handler is None:
                    raise OSError(f"I2C NACK at 0x{addr:02x}")
                return handler(tx, rx_len)
            if self._smbus is not None:
                import smbus2  # type: ignore[import-untyped]

                msgs = []
                if tx:
                    msgs.append(smbus2.i2c_msg.write(addr, tx))
                rd = None
                if rx_len > 0:
                    rd = smbus2.i2c_msg.read(addr, rx_len)
                    msgs.append(rd)
                if msgs:
                    self._smbus.i2c_rdwr(*msgs)
                return bytes(rd) if rd is not None else b""
            if self._fd is None:
                raise RuntimeError("LinuxI2CDriver is not connected")
            fcntl.ioctl(self._fd, I2C_SLAVE, addr)
            if tx:
                os.write(self._fd, tx)
            return os.read(self._fd, rx_len) if rx_len > 0 else b""

    async def write(self, addr: int, data: bytes) -> None:
        await asyncio.to_thread(self._xfer_sync, addr, data, 0)

    async def read(self, addr: int, length: int) -> bytes:
        return await asyncio.to_thread(self._xfer_sync, addr, b"", length)

    async def write_read(self, addr: int, tx: bytes, rx_len: int) -> bytes:
        return await asyncio.to_thread(self._xfer_sync, addr, tx, rx_len)

    async def scan(self, start: int = 0x08, end: int = 0x77) -> list[int]:
        """Probe valid 7-bit I2C addresses and return responding devices."""
        def _do_scan() -> list[int]:
            found: list[int] = []
            for a in range(start, end + 1):
                try:
                    self._xfer_sync(a, b"", 1)
                    found.append(a)
                except OSError:
                    continue
            return found

        return await asyncio.to_thread(_do_scan)


# --------------------------------------------------------------------------- Linux SPI (/dev/spidevB.C)


class LinuxSPIDriver(BusDriver):
    """Real Linux ``/dev/spidev<bus>.<cs>`` driver via ``spidev`` or raw ``/dev/spidev*``."""

    def __init__(self, bus: int = 0, cs: int = 0, *, mode: int = 0, speed_hz: int = 1_000_000,
                 mock_xfer: Callable[[bytes], bytes] | None = None) -> None:
        super().__init__(f"linux-spi-{bus}.{cs}")
        self.bus = bus
        self.cs = cs
        self.mode = mode
        self.speed_hz = speed_hz
        self._mock = mock_xfer
        self._spi: Any = None
        self._fd: int | None = None
        self._lock = threading.Lock()

    async def connect(self) -> None:
        if self._mock is not None:
            self.connected = True
            return
        try:
            import spidev  # type: ignore[import-untyped]

            s = spidev.SpiDev()
            s.open(self.bus, self.cs)
            s.mode = self.mode
            s.max_speed_hz = self.speed_hz
            self._spi = s
            self.connected = True
            return
        except Exception:
            pass
        dev = f"/dev/spidev{self.bus}.{self.cs}"
        if not os.path.exists(dev):
            raise FileNotFoundError(f"SPI device {dev} not present")
        fd = os.open(dev, os.O_RDWR)
        fcntl.ioctl(fd, SPI_IOC_WR_MODE, struct.pack("B", self.mode))
        fcntl.ioctl(fd, SPI_IOC_WR_MAX_SPEED_HZ, struct.pack("I", self.speed_hz))
        self._fd = fd
        self.connected = True

    async def disconnect(self) -> None:
        self.connected = False
        with self._lock:
            if self._spi is not None:
                with contextlib.suppress(Exception):
                    self._spi.close()
                self._spi = None
            if self._fd is not None:
                with contextlib.suppress(OSError):
                    os.close(self._fd)
                self._fd = None

    async def transfer(self, data: bytes) -> bytes:
        def _sync() -> bytes:
            with self._lock:
                if self._mock is not None:
                    return self._mock(data)
                if self._spi is not None:
                    return bytes(self._spi.xfer2(list(data)))
                if self._fd is None:
                    raise RuntimeError("LinuxSPIDriver not connected")
                os.write(self._fd, data)
                return os.read(self._fd, len(data))

        return await asyncio.to_thread(_sync)


# --------------------------------------------------------------------------- Linux GPIOChip (§17.3)


@dataclass
class _PinState:
    direction: str = "input"  # "input" | "output"
    level: int = 0
    safe_level: int = 0
    pull: str = "none"


class GPIOChip(Driver):
    """BHMS §17.3 Linux ``/dev/gpiochipN`` driver (real ``gpiod`` v1/v2 line requests, or explicit virtual mode).

    Enforces deterministic safe-state restoration on ``safe_all()`` and provides hardware E-stop
    edge monitoring hookable directly into :class:`~bhms.runtime.stop_thread.StopWatchdogThread`.
    """

    def __init__(self, chip: str = "/dev/gpiochip0", *, virtual: bool = False) -> None:
        self.name = f"gpio:{chip}"
        self.chip = chip
        self._explicit_virtual = virtual
        self.virtual = virtual or (not os.path.exists(chip))
        self.connected = False
        self._pins: dict[int, _PinState] = {}
        self._edge_callbacks: dict[int, list[Callable[[int, int], Any]]] = {}
        self._gpiod: Any = None
        self._gpiod_chip: Any = None
        self._gpiod_lines: dict[int, Any] = {}  # pin -> gpiod v2 LineRequest or v1 Line
        self._gpiod_v2 = False
        self._edge_threads: dict[int, threading.Thread] = {}
        self._stop_edges = threading.Event()
        self._lock = threading.Lock()

    async def connect(self) -> None:
        self._stop_edges.clear()
        if not self.virtual:
            try:
                import gpiod  # type: ignore[import-untyped]
            except ImportError as exc:
                raise RuntimeError(
                    f"GPIO device {self.chip} exists but python 'gpiod' is not installed; "
                    "install gpiod or explicitly pass virtual=True for simulation"
                ) from exc
            self._gpiod = gpiod
            self._gpiod_v2 = hasattr(gpiod, "request_lines") and hasattr(gpiod, "LineSettings")
            if not self._gpiod_v2:
                self._gpiod_chip = gpiod.Chip(self.chip)
        self.connected = True

    def _release_line_locked(self, pin: int) -> None:
        req = self._gpiod_lines.pop(pin, None)
        if req is not None:
            with contextlib.suppress(Exception):
                req.release()

    def _hw_configure_locked(self, pin: int, direction: str, safe_level: int, pull: str) -> None:
        if self.virtual or self._gpiod is None:
            return
        self._release_line_locked(pin)
        gpiod = self._gpiod
        if self._gpiod_v2:
            d_enum = gpiod.line.Direction.OUTPUT if direction == "output" else gpiod.line.Direction.INPUT
            kwargs: dict[str, Any] = {"direction": d_enum}
            if direction == "output":
                kwargs["output_value"] = gpiod.line.Value.ACTIVE if safe_level else gpiod.line.Value.INACTIVE
            if pull in ("up", "down") and hasattr(gpiod.line, "Bias"):
                kwargs["bias"] = gpiod.line.Bias.PULL_UP if pull == "up" else gpiod.line.Bias.PULL_DOWN
            self._gpiod_lines[pin] = gpiod.request_lines(
                self.chip, consumer="bhms", config={pin: gpiod.LineSettings(**kwargs)},
            )
        elif self._gpiod_chip is not None:
            line = self._gpiod_chip.get_line(pin)
            if direction == "output":
                line.request(consumer="bhms", type=gpiod.LINE_REQ_DIR_OUT, default_vals=[1 if safe_level else 0])
            else:
                line.request(consumer="bhms", type=gpiod.LINE_REQ_DIR_IN)
            self._gpiod_lines[pin] = line

    def _hw_write_locked(self, pin: int, lvl: int) -> None:
        if self.virtual or self._gpiod is None:
            return
        req = self._gpiod_lines.get(pin)
        if req is None:
            self._hw_configure_locked(pin, "output", lvl, "none")
            return
        if self._gpiod_v2:
            val = self._gpiod.line.Value.ACTIVE if lvl else self._gpiod.line.Value.INACTIVE
            req.set_value(pin, val)
        else:
            req.set_value(lvl)

    def _hw_read_locked(self, pin: int) -> int | None:
        if self.virtual or self._gpiod is None:
            return None
        req = self._gpiod_lines.get(pin)
        if req is None:
            self._hw_configure_locked(pin, "input", 0, "none")
            req = self._gpiod_lines.get(pin)
        if req is None:
            return None
        if self._gpiod_v2:
            val = req.get_value(pin)
            return 1 if val == self._gpiod.line.Value.ACTIVE else 0
        return 1 if req.get_value() else 0

    async def disconnect(self) -> None:
        self.connected = False
        self._stop_edges.set()
        self.safe_all()
        with self._lock:
            for pin in list(self._gpiod_lines):
                self._release_line_locked(pin)
            if self._gpiod_chip is not None:
                with contextlib.suppress(Exception):
                    self._gpiod_chip.close()
                self._gpiod_chip = None
            threads = list(self._edge_threads.values())
            self._edge_threads.clear()
        for t in threads:
            t.join(timeout=0.5)

    async def emergency_stop(self, reason: str = "stop") -> None:
        self.safe_all()

    def configure(self, pin: int, direction: str, *, safe_level: int = 0, pull: str = "none") -> None:
        if direction not in ("input", "output"):
            raise ValueError("direction must be 'input' or 'output'")
        with self._lock:
            self._pins[pin] = _PinState(direction=direction, level=safe_level if direction == "output" else 0,
                                        safe_level=safe_level, pull=pull)
            self._hw_configure_locked(pin, direction, safe_level, pull)

    def write(self, pin: int, level: int) -> None:
        lvl = 1 if level else 0
        with self._lock:
            st = self._pins.get(pin)
            if st is None:
                st = self._pins[pin] = _PinState(direction="output", level=lvl)
            if st.direction != "output":
                raise PermissionError(f"GPIO pin {pin} is configured as input")
            self._hw_write_locked(pin, lvl)
            st.level = lvl

    def read(self, pin: int) -> int:
        with self._lock:
            hw = self._hw_read_locked(pin)
            if hw is not None:
                st = self._pins.setdefault(pin, _PinState(direction="input", level=hw))
                st.level = hw
                return hw
            st = self._pins.get(pin)
            return st.level if st is not None else 0

    def inject_edge(self, pin: int, level: int) -> None:
        """Simulate or deliver a hardware GPIO edge interrupt (e.g. physical E-stop mushroom switch)."""
        lvl = 1 if level else 0
        with self._lock:
            st = self._pins.setdefault(pin, _PinState(direction="input", level=lvl))
            st.level = lvl
            cbs = list(self._edge_callbacks.get(pin, ()))
        for cb in cbs:
            try:
                cb(pin, lvl)
            except Exception:
                log.exception("GPIO edge callback failed on pin %d", pin)

    def watch_edge(self, pin: int, callback: Callable[[int, int], Any]) -> None:
        with self._lock:
            self._edge_callbacks.setdefault(pin, []).append(callback)
            if not self.virtual and self._gpiod is not None and self._gpiod_v2 and pin not in self._edge_threads:
                gpiod = self._gpiod

                def _watch() -> None:
                    try:
                        with gpiod.request_lines(
                            self.chip, consumer="bhms-edge",
                            config={pin: gpiod.LineSettings(direction=gpiod.line.Direction.INPUT,
                                                            edge_detection=gpiod.line.Edge.BOTH)},
                        ) as req:
                            while not self._stop_edges.is_set():
                                if req.wait_edge_events(timeout=0.2):
                                    for ev in req.read_edge_events():
                                        lvl = 1 if ev.event_type == ev.Type.RISING_EDGE else 0
                                        self.inject_edge(pin, lvl)
                    except Exception:
                        log.exception("gpiod edge monitor stopped for pin %d", pin)

                th = threading.Thread(target=_watch, name=f"bhms-gpio-edge-{pin}", daemon=True)
                self._edge_threads[pin] = th
                th.start()

    def safe_all(self) -> None:
        """Synchronously drive every configured output pin back to its declared ``safe_level``."""
        with self._lock:
            for pin, st in self._pins.items():
                if st.direction == "output":
                    with contextlib.suppress(Exception):
                        self._hw_write_locked(pin, st.safe_level)
                    st.level = st.safe_level


# --------------------------------------------------------------------------- Sysfs PWM, IIO ADC, 1-Wire (w1)


class SysfsPWMDriver:
    """Linux ``/sys/class/pwm/pwmchipN/pwmM`` driver (exports real sysfs channels; safe root override for tests)."""

    def __init__(self, chip: int = 0, channel: int = 0, *, sysfs_root: str | Path = "/sys/class/pwm") -> None:
        self.chip = int(chip)
        self.channel = int(channel)
        self.sysfs_root = Path(sysfs_root)
        self.chip_dir = self.sysfs_root / f"pwmchip{self.chip}"
        self.base = self.chip_dir / f"pwm{self.channel}"

    def _ensure_exported(self) -> None:
        if self.base.exists():
            return
        export_file = self.chip_dir / "export"
        if export_file.exists():
            with contextlib.suppress(OSError):
                export_file.write_text(str(self.channel))
        elif not str(self.sysfs_root).startswith("/sys"):
            self.base.mkdir(parents=True, exist_ok=True)
        else:
            raise FileNotFoundError(f"PWM chip export file {export_file} not found")

    def set_pwm(self, period_ns: int, duty_cycle_ns: int, *, enable: bool = True) -> None:
        if period_ns <= 0:
            raise ValueError(f"period_ns {period_ns} must be positive")
        if duty_cycle_ns < 0 or duty_cycle_ns > period_ns:
            raise ValueError(f"duty_cycle_ns {duty_cycle_ns} must be within 0..{period_ns}")
        self._ensure_exported()
        (self.base / "period").write_text(str(int(period_ns)))
        (self.base / "duty_cycle").write_text(str(int(duty_cycle_ns)))
        (self.base / "enable").write_text("1" if enable else "0")

    def disable(self) -> None:
        if (self.base / "enable").exists():
            (self.base / "enable").write_text("0")


class IIOAdcDriver:
    """Linux Industrial I/O ``/sys/bus/iio/devices/iio:deviceN`` ADC reader."""

    def __init__(self, device: int = 0, *, sysfs_root: str | Path = "/sys/bus/iio/devices") -> None:
        self.base = Path(sysfs_root) / f"iio:device{device}"

    def read_volts(self, channel: int) -> float:
        raw = float((self.base / f"in_voltage{channel}_raw").read_text().strip())
        scale_path = self.base / f"in_voltage{channel}_scale"
        scale = float(scale_path.read_text().strip()) if scale_path.exists() else 1.0
        return round((raw * scale) / 1000.0, 6)


class W1ThermDriver:
    """Linux 1-Wire DS18B20 temperature reader (``/sys/bus/w1/devices/28-*/w1_slave``)."""

    def __init__(self, sensor_id: str, *, sysfs_root: str | Path = "/sys/bus/w1/devices") -> None:
        self.slave_path = Path(sysfs_root) / sensor_id / "w1_slave"

    def read_celsius(self) -> float:
        text = self.slave_path.read_text(encoding="utf-8")
        lines = text.strip().splitlines()
        if len(lines) < 2 or not lines[0].strip().endswith("YES"):
            raise IOError(f"1-Wire CRC check failed on {self.slave_path}")
        marker = "t="
        idx = lines[1].find(marker)
        if idx < 0:
            raise IOError("malformed w1_slave output")
        return round(int(lines[1][idx + 2 :].strip()) / 1000.0, 3)


# --------------------------------------------------------------------------- Modbus RTU CRC-16 + Posix RS-485 Serial


def build_modbus_rtu_read_holding(slave_id: int, start_addr: int, count: int) -> bytes:
    return ModbusDriver.read_request(slave_id, start_addr, count)


def verify_modbus_rtu_frame(frame: bytes) -> bytes:
    if len(frame) < 4:
        raise ValueError("Modbus RTU frame too short")
    body, got = frame[:-2], struct.unpack("<H", frame[-2:])[0]
    if modbus_crc16(body) != got:
        raise ValueError("Modbus RTU CRC-16 mismatch")
    return body


class PosixSerialDriver(Driver):
    """POSIX serial / RS-485 driver backed by ``pyserial`` with optional RS-485 ioctl and Modbus RTU helper."""

    def __init__(self, port: str, baudrate: int = 115200, *, timeout: float = 1.0,
                 rs485: bool = False, mock_exchange: Callable[[bytes], bytes] | None = None) -> None:
        self.name = f"serial:{port}"
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self.rs485 = rs485
        self.connected = False
        self._mock = mock_exchange
        self._ser: Any = None
        self._lock = threading.Lock()

    async def connect(self) -> None:
        if self._mock is not None:
            self.connected = True
            return
        import serial  # type: ignore[import-untyped]

        ser = serial.Serial(self.port, baudrate=self.baudrate, timeout=self.timeout)
        if self.rs485:
            with contextlib.suppress(OSError):
                # struct serial_rs485 (flags + 7 u32s = 32 bytes)
                fcntl.ioctl(ser.fileno(), TIOCSRS485, struct.pack("IIIIIIII", SER_RS485_ENABLED, 0, 0, 0, 0, 0, 0, 0))
        self._ser = ser
        self.connected = True

    async def disconnect(self) -> None:
        self.connected = False
        with self._lock:
            if self._ser is not None:
                with contextlib.suppress(Exception):
                    self._ser.close()
                self._ser = None

    async def exchange(self, tx: bytes, rx_len: int = 64) -> bytes:
        def _sync() -> bytes:
            with self._lock:
                if self._mock is not None:
                    return self._mock(tx)
                if self._ser is None:
                    raise RuntimeError("PosixSerialDriver not connected")
                self._ser.reset_input_buffer()
                self._ser.write(tx)
                self._ser.flush()
                return bytes(self._ser.read(rx_len))

        return await asyncio.to_thread(_sync)

    async def modbus_read_holding(self, slave_id: int, start_addr: int, count: int) -> list[int]:
        req = build_modbus_rtu_read_holding(slave_id, start_addr, count)
        resp = await self.exchange(req, rx_len=5 + 2 * count)
        return ModbusDriver.holding_reply(resp, slave_id, count)


# --------------------------------------------------------------------------- SocketCAN (Linux AF_CAN)


class SocketCANDriver(BusDriver):
    """Native Linux ``socket.AF_CAN`` (SocketCAN) raw CAN 2.0 frame driver with mock bus injection."""

    CAN_FRAME_FMT = "=IB3x8s"

    def __init__(self, interface: str = "can0", *, mock_rx: list[tuple[int, bytes]] | None = None) -> None:
        super().__init__(f"socketcan:{interface}")
        self.interface = interface
        self._mock_rx = mock_rx
        self._mock_tx: list[tuple[int, bytes]] = []
        self._sock: socket.socket | None = None

    async def connect(self) -> None:
        if self._mock_rx is not None:
            self.connected = True
            return
        if not hasattr(socket, "AF_CAN"):
            raise OSError("AF_CAN not supported on this platform")
        sock = socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW)
        sock.bind((self.interface,))
        sock.settimeout(0.5)
        self._sock = sock
        self.connected = True

    async def disconnect(self) -> None:
        self.connected = False
        if self._sock is not None:
            with contextlib.suppress(OSError):
                self._sock.close()
            self._sock = None

    async def send_frame(self, arb_id: int, payload: bytes) -> None:
        if len(payload) > 8:
            raise ValueError("Classic CAN payload max 8 bytes")
        if self._mock_rx is not None:
            self._mock_tx.append((arb_id, payload))
            return
        if self._sock is None:
            raise RuntimeError("SocketCANDriver not connected")
        raw = struct.pack(self.CAN_FRAME_FMT, arb_id, len(payload), payload.ljust(8, b"\x00"))
        await asyncio.to_thread(self._sock.send, raw)

    async def recv_frame(self, timeout: float = 0.5) -> tuple[int, bytes] | None:
        if self._mock_rx is not None:
            return self._mock_rx.pop(0) if self._mock_rx else None
        if self._sock is None:
            raise RuntimeError("SocketCANDriver not connected")
        self._sock.settimeout(timeout)
        try:
            raw = await asyncio.to_thread(self._sock.recv, 16)
        except TimeoutError:
            return None
        arb_id, dlc, data = struct.unpack(self.CAN_FRAME_FMT, raw)
        return arb_id & 0x1FFFFFFF, data[:dlc]


# --------------------------------------------------------------------------- SCPI / USBTMC / TCP (:5025)


class VisaSCPIDriver(Driver):
    """SCPI instrument driver over raw TCP ``host:port`` (default 5025), ``/dev/usbtmc*``, or ``pyvisa``."""

    def __init__(self, resource: str, *, timeout: float = 3.0,
                 mock_handler: Callable[[str], str | None] | None = None) -> None:
        self.name = f"scpi:{resource}"
        self.resource = resource
        self.timeout = timeout
        self.connected = False
        self._mock = mock_handler
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._fd: int | None = None

    async def connect(self) -> None:
        if self._mock is not None:
            self.connected = True
            return
        if self.resource.startswith("tcp://"):
            parsed = urlparse(self.resource)
            host = parsed.hostname
            if not host:
                raise ValueError(f"invalid SCPI tcp resource {self.resource!r}")
            port = parsed.port if parsed.port is not None else 5025
            self._reader, self._writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=self.timeout
            )
            self.connected = True
        elif self.resource.startswith("/dev/usbtmc"):
            self._fd = os.open(self.resource, os.O_RDWR)
            self.connected = True
        else:
            raise ValueError(f"unsupported SCPI resource {self.resource!r}; use tcp://host:5025 or /dev/usbtmcN")

    async def disconnect(self) -> None:
        self.connected = False
        if self._writer is not None:
            self._writer.close()
            with contextlib.suppress(Exception):
                await self._writer.wait_closed()
            self._writer = self._reader = None
        if self._fd is not None:
            with contextlib.suppress(OSError):
                os.close(self._fd)
            self._fd = None

    async def write_cmd(self, cmd: str) -> None:
        line = (cmd.rstrip("\r\n") + "\n").encode("ascii")
        if self._mock is not None:
            self._mock(cmd.strip())
            return
        if self._writer is not None:
            self._writer.write(line)
            await self._writer.drain()
        elif self._fd is not None:
            await asyncio.to_thread(os.write, self._fd, line)
        else:
            raise RuntimeError("VisaSCPIDriver not connected")

    async def query(self, cmd: str) -> str:
        if self._mock is not None:
            ans = self._mock(cmd.strip())
            return "" if ans is None else ans
        await self.write_cmd(cmd)
        if self._reader is not None:
            raw = await asyncio.wait_for(self._reader.readline(), timeout=self.timeout)
            return raw.decode("ascii", errors="replace").strip()
        if self._fd is not None:
            raw = await asyncio.to_thread(os.read, self._fd, 4096)
            return raw.decode("ascii", errors="replace").strip()
        raise RuntimeError("VisaSCPIDriver not connected")


# --------------------------------------------------------------------------- V4L2 / OpenCV Camera Driver


class V4L2CameraDriver(Driver):
    """V4L2 / OpenCV camera frame grabber producing PNG/JPEG bytes for BHMS ``streams/*``."""

    def __init__(self, index: int = 0, *, width: int = 640, height: int = 480,
                 mock_frame_fn: Callable[[], bytes] | None = None) -> None:
        self.name = f"v4l2:{index}"
        self.index = index
        self.width = width
        self.height = height
        self.connected = False
        self._mock = mock_frame_fn
        self._cap: Any = None
        self._lock = threading.Lock()

    async def connect(self) -> None:
        if self._mock is not None:
            self.connected = True
            return
        import cv2  # type: ignore[import-untyped]

        cap = cv2.VideoCapture(self.index)
        if not cap.isOpened():
            raise RuntimeError(f"cannot open V4L2 camera index {self.index}")
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
        self._cap = cap
        self.connected = True

    async def disconnect(self) -> None:
        self.connected = False
        with self._lock:
            if self._cap is not None:
                with contextlib.suppress(Exception):
                    self._cap.release()
                self._cap = None

    async def capture_png(self) -> bytes:
        if self._mock is not None:
            return self._mock()
        import cv2  # type: ignore[import-untyped]

        def _grab() -> bytes:
            with self._lock:
                if self._cap is None:
                    raise RuntimeError("V4L2CameraDriver not connected")
                ok, frame = self._cap.read()
                if not ok or frame is None:
                    raise IOError("camera frame capture failed")
                ok_enc, buf = cv2.imencode(".png", frame)
                if not ok_enc:
                    raise IOError("PNG encoding failed")
                return bytes(buf.tobytes())

        return await asyncio.to_thread(_grab)


__all__ = [
    "GPIOChip",
    "IIOAdcDriver",
    "LinuxI2CDriver",
    "LinuxSPIDriver",
    "PosixSerialDriver",
    "SocketCANDriver",
    "SysfsPWMDriver",
    "V4L2CameraDriver",
    "VisaSCPIDriver",
    "W1ThermDriver",
    "build_modbus_rtu_read_holding",
    "modbus_crc16",
    "verify_modbus_rtu_frame",
]
