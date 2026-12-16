"""MicroPython RP2 USB-CDC objective witness. External MCP3008, dedicated Pico."""

import sys, time, machine, os, binascii, json
from proof import challenge, stable, Monitor
import select
from machine import Pin, SPI

strobes = [Pin(n, Pin.OUT, value=0) for n in (2, 3, 4, 5, 6)]
spi = SPI(
    0, baudrate=100000, polarity=0, phase=0, sck=Pin(18), mosi=Pin(19), miso=Pin(16)
)
cs = Pin(17, Pin.OUT, value=1)
BOOT = binascii.hexlify(os.urandom(8)).decode()


def adc(ch):
    buf = bytearray([1, (8 + ch) << 4, 0])
    recv = bytearray(3)
    cs.value(0)
    try:
        spi.write_readinto(buf, recv)
    finally:
        cs.value(1)
    return ((recv[1] & 3) << 8) | recv[2]


def phase():
    time.sleep_us(1200)
    # Discard one conversion after changing mux channels. Slow acquisition
    # permits the local 1 nF reservoir and 100k/215k network to settle.
    row = []
    for i in range(6):
        adc(i)
        row.append(adc(i))
    return row


def burst():
    rows = [phase()]
    for s in strobes:
        try:
            s.value(1)
            rows.append(phase())
        finally:
            s.value(0)
        time.sleep_us(800)
    rows.append(phase())
    return rows


count = 0
last = ""
monitor = Monitor()
last_scan = None


def scan():
    global last_scan
    frame = burst()
    now = time.ticks_ms()
    monitor.update(
        frame, None if last_scan is None else time.ticks_diff(now, last_scan)
    )
    last_scan = now
    return frame


poll = select.poll()
# Binary readinto(1) on a polled stream never waits for a second character.
# RP2 stdio also provides readinto on builds without the separate buffer wrapper.
usb = getattr(sys.stdin, "buffer", sys.stdin)
poll.register(usb, select.POLLIN)
one = bytearray(1)
pending = bytearray()
discard = False
while True:
    scan()
    nonce = None
    # Bound both memory and time away from background optical scans under a continuous
    # input stream. Discard the complete bad line; its suffix cannot become a request.
    for _ in range(64):
        ready = poll.poll(0)
        if not ready or not (ready[0][1] & select.POLLIN):
            break
        if usb.readinto(one) != 1:
            break
        ch = one[0]
        if ch == 10 or ch == 13:
            if not discard and pending:
                nonce = challenge(pending.decode())
            pending = bytearray()
            discard = False
            if nonce is not None:
                break
        elif not discard:
            if len(pending) >= 32 or not (ch == 9 or 32 <= ch <= 126):
                pending = bytearray()
                discard = True
            else:
                pending.append(ch)
    if nonce is None or nonce == last:
        continue
    last = nonce
    count += 1
    t = time.ticks_ms()
    frames = []
    try:
        for i in range(3):
            if i:
                time.sleep_ms(12)
            frames.append(scan())
        observed, detail = stable(frames)
        if observed != monitor.last or monitor.release is None:
            observed, detail = None, "unproved departure or changed identity"
        out = {
            "uid": binascii.hexlify(machine.unique_id()).decode(),
            "seat_epoch": monitor.epoch,
            "continuity_epoch": monitor.continuity_epoch,
            "departure": monitor.release,
            "v": "OR1",
            "nonce": nonce,
            "boot": BOOT,
            "seq": count,
            "ms": time.ticks_diff(time.ticks_ms(), t),
            "raw": frames,
            "objective": observed,
            "reason": detail,
        }
        print(json.dumps(out))
    finally:
        for s in strobes:
            s.value(0)
