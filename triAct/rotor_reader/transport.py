"""Single-owner bounded Linux CDC line transport for the RR1 observation command."""

import json
import os
import select
import time
from triAct.firmware.link import SerialPort
from .reader import MAX_RTT_NS, WitnessError, text_id


def unique_fields(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise WitnessError("Repeated field in rotor bridge reply")
        result[k] = v
    return result


class LineBridge:
    def __init__(self, path):
        self.port = SerialPort(path, timeout=MAX_RTT_NS / 1e9)

    def query(self, challenge):
        if not text_id(challenge, 32):
            raise WitnessError("Invalid bridge challenge")
        fd = self.port.fd
        command = f"RR1 {challenge}\n".encode("ascii")
        end = time.monotonic() + self.port.timeout
        count = 0
        while count < len(command):
            if not select.select([], [fd], [], max(0.0, end - time.monotonic()))[1]:
                raise TimeoutError("Rotor challenge write timed out")
            count += os.write(fd, command[count:])
        message = bytearray()
        while len(message) < 4096 and time.monotonic() < end:
            if not select.select([fd], [], [], max(0.0, end - time.monotonic()))[0]:
                break
            piece = os.read(fd, 4096 - len(message))
            if not piece:
                raise OSError("Rotor reader disconnected")
            message.extend(piece)
            if b"\n" in message:
                if message.count(b"\n") != 1 or not message.endswith(b"\n"):
                    raise WitnessError("Unexpected extra bridge data")
                return json.loads(message, object_pairs_hook=unique_fields)
        raise WitnessError("Timed-out or overlength rotor response")

    def close(self):
        self.port.close()
