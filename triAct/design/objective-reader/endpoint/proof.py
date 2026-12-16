"""Shared fail-closed decoder. Every frame carries raw ADC values from seven phases."""

IDS = ("4x", "10x", "40x")
DARK = (610, 775)
LIT = (0, 240)
BLOCK_DELTA = 45
SHUNT_OFF = 10
SHUNT_ON = (32, 68)
MAX_SCAN_GAP_MS = 250


def inside(v, limits):
    return limits[0] <= v <= limits[1]


def read_bits(rows, reject_clipping=False):
    if not isinstance(rows, (list, tuple)) or len(rows) != 7:
        return None, "phase count"
    if any(
        not isinstance(r, (list, tuple))
        or len(r) != 6
        or any(type(v) != int or not 0 <= v <= 1023 for v in r)
        for r in rows
    ):
        return None, "ADC shape"
    if reject_clipping and any(v in (0, 1023) for row in rows for v in row[:5]):
        return None, "receiver ADC clipped"
    before, after = rows[0], rows[6]
    if before[5] > SHUNT_OFF or after[5] > SHUNT_OFF:
        return None, "LED off current"
    if any(not inside(r[i], DARK) for r in (before, after) for i in range(5)):
        return None, "dark/EOL"
    if any(abs(before[i] - after[i]) > 20 for i in range(5)):
        return None, "ambient drift"
    for i in range(5):
        on = rows[i + 1]
        if not inside(on[5], SHUNT_ON):
            return None, "strobe current"
        if any(abs(on[j] - before[j]) > BLOCK_DELTA for j in range(5) if j != i):
            return None, "optical crosstalk or wrong strobe"
    bits = []
    for i in range(5):
        on = rows[i + 1]
        if inside(on[i], LIT):
            bits.append(1)
        elif abs(on[i] - before[i]) <= BLOCK_DELTA:
            bits.append(0)
        else:
            return None, "partially shaded"
    return bits, "valid"


def decode(rows):
    bits, reason = read_bits(rows)
    if bits is None:
        return None, reason
    if bits[3:] != [1, 1] or sum(bits[:3]) != 1:
        return None, "registration, depth or one-hot mismatch"
    return IDS[bits[:3].index(1)], "valid"


def stable(frames):
    if len(frames) != 3:
        return None, "three bursts required"
    states = [decode(x) for x in frames]
    if any(s[0] is None for s in states):
        return next(s for s in states if s[0] is None)
    if len(set(x[0] for x in states)) != 1:
        return None, "changed during capture"
    return states[0]


def challenge(text):
    parts = text.strip().split()
    if (
        len(parts) == 2
        and parts[0] == "OQ1"
        and len(parts[1]) == 16
        and all(c in "0123456789abcdef" for c in parts[1])
    ):
        return parts[1]
    return None


class Monitor:
    """A stationary high seat signal cannot authorize a newly indexed objective."""

    def __init__(self):
        self.release = None
        self.last = None
        self.armed = False
        self.epoch = 0
        self.in_departure = False
        self.exhausted = False
        self.continuity_epoch = 0
        self.in_fault = False

    def interrupt(self):
        self.continuity_epoch = min(self.continuity_epoch + 1, 0xFFFFFFFF)
        self.release = None
        self.last = None
        self.armed = False
        self.in_departure = False

    def update(self, frame, interval_ms=None):
        # A long blind interval breaks the observation chain even if both endpoint poses look alike.
        if interval_ms is not None and not 0 <= interval_ms <= MAX_SCAN_GAP_MS:
            self.interrupt()
        bits, reason = read_bits(frame, reject_clipping=True)
        hard_fault = bits is None and reason != "partially shaded"
        if hard_fault and not self.in_fault:
            self.interrupt()
        self.in_fault = hard_fault
        observed = None
        if bits is not None and bits[3:] == [1, 1] and sum(bits[:3]) == 1:
            observed = IDS[bits[:3].index(1)]
        if self.exhausted:
            return None
        if bits is not None and bits[-1] == 1:
            self.in_departure = False
        if bits is None:
            self.last = None
            if reason != "partially shaded":
                self.release = None
                self.armed = False
        elif bits[-1] == 0:
            if not self.in_departure:
                if self.epoch == 0xFFFFFFFF:
                    self.exhausted = True
                    self.last = None
                    self.release = None
                    return None
                self.epoch += 1
                self.in_departure = True
            self.release = frame
            self.last = None
            self.armed = True
        elif observed is None:
            self.last = None
        elif self.armed:
            self.last = observed
            self.armed = False
        elif self.last != observed:
            self.last = None
            self.release = None
        return self.last
