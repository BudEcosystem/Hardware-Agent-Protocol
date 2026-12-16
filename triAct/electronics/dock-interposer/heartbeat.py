"""One synchronous RTS edge per fresh service-loop call. Importing this module opens no port."""

import array
import fcntl
import os
from pathlib import Path
import re
import termios
import time


class HostHeartbeat:
    """The owner supplies its freshly observed health, once per ordinary service iteration."""

    def __init__(self, by_id, usb_serial):
        path = Path(by_id)
        if (
            path.parent != Path("/dev/serial/by-id")
            or not path.is_symlink()
            or not usb_serial
        ):
            raise ValueError("Enroll one FTDI by-id path and its actual USB serial")
        node = path.resolve(strict=True)
        if node.parent != Path("/dev") or not re.fullmatch(r"ttyUSB[0-9]+", node.name):
            raise ValueError(
                "The enrolled cable must resolve to a USB serial character device"
            )
        self.fd = os.open(node, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK | os.O_CLOEXEC)
        self.last = None
        self.level = False
        try:
            fcntl.ioctl(self.fd, termios.TIOCEXCL)
            fd_stat = os.fstat(self.fd)
            import stat

            sys_node = (
                Path("/sys/dev/char")
                / f"{os.major(fd_stat.st_rdev)}:{os.minor(fd_stat.st_rdev)}"
            )
            identity = next(
                (
                    p
                    for p in sys_node.resolve(strict=True).parents
                    if (p / "idVendor").exists()
                ),
                None,
            )
            if (
                not stat.S_ISCHR(fd_stat.st_mode)
                or identity is None
                or [
                    (identity / k).read_text().strip()
                    for k in ("idVendor", "idProduct", "serial")
                ]
                != ["0403", "6001", usb_serial]
                or os.stat(node).st_rdev != fd_stat.st_rdev
            ):
                raise ValueError(
                    "Open file descriptor differs from the registered FT232R cable"
                )
            options = termios.tcgetattr(self.fd)
            options[2] &= ~termios.CRTSCTS
            options[2] |= termios.CLOCAL
            termios.tcsetattr(self.fd, termios.TCSANOW, options)
            self._write(False)
        except BaseException:
            self.close()
            raise

    def _write(self, asserted):
        fcntl.ioctl(
            self.fd,
            termios.TIOCMBIS if asserted else termios.TIOCMBIC,
            array.array("i", [termios.TIOCM_RTS]),
        )
        self.level = asserted

    def tick(self, *, healthy, observation_ns):
        now = time.monotonic_ns()
        if (
            self.fd is None
            or type(healthy) is not bool
            or not healthy
            or type(observation_ns) is not int
            or not 0 <= now - observation_ns <= 50_000_000
            or self.last is not None
            and observation_ns <= self.last
        ):
            self.close()
            raise RuntimeError(
                "Lost current control-loop health or its monotonic observation"
            )
        # An overloaded/past-due owner must let the physical watchdog trip. It cannot
        # replay a queue of missed clock edges to keep a stale reservation alive.
        if self.last is not None and observation_ns - self.last > 75_000_000:
            self.close()
            raise RuntimeError("Missed normal host heartbeat cadence")
        if self.last is not None and observation_ns - self.last < 15_000_000:
            return False
        self._write(not self.level)
        self.last = observation_ns
        return True

    def close(self):
        if self.fd is not None:
            try:
                self._write(False)
            finally:
                os.close(self.fd)
                self.fd = None
