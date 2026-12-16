"""DC transfer from a PNP fibre amplifier and field termination to an EL3068 sample."""

from dataclasses import dataclass
from math import exp

ADC_MAX = 4095
ADC_FS = 10.0
# Deliberate gaps between the validated DC bands are faults.
WINDOWS = {"dark": (1.9, 3.1), "light": (3.65, 5.57)}


@dataclass(frozen=True)
class Channel:
    supply: float = 24
    bias: float = 4700
    series: float = 1500
    shunt: float = 3300
    top: float = 9980
    bottom: float = 3935
    input_ohms: float = float("inf")
    cable_ohms: float = 0
    output_drop: float = 0
    off_amps: float = 0
    adc_error: float = 0

    def voltage(self, optical, fault=None):
        bottom = 1 / (1 / self.bottom + 1 / self.input_ohms)
        load = 1 / (1 / self.shunt + 1 / (self.top + bottom))
        if fault in ("open", "short_0V"):
            return 0.0
        if fault == "short_24V":
            line = self.supply * load / (self.cable_ohms + load)
        else:
            # Norton equivalent of the 4k7 field bias and PNP branch.
            conductance = 1 / self.bias
            current = self.supply / self.bias
            if optical == "light":
                conductance += 1 / self.series
                current += (self.supply - self.output_drop) / self.series
            elif optical == "dark":
                current += self.off_amps
            else:
                raise ValueError("unknown optical state")
            line = current * load / (1 + conductance * (self.cable_ohms + load))
        return line * bottom / (self.top + bottom)

    def sample(self, optical, fault=None):
        voltage = self.voltage(optical, fault) + self.adc_error
        return min(ADC_MAX, max(0, round(voltage * ADC_MAX / ADC_FS)))


def decode(code):
    if type(code) is int and 0 <= code <= ADC_MAX:
        voltage = code * ADC_FS / ADC_MAX
        for state, (low, high) in WINDOWS.items():
            if low <= voltage <= high:
                return state
    return "fault"


class Acquisition:
    """Settle a simulated multiplexed input after a change to optics or cabling.

    Each observation advances a new 100 ms acquisition window in the fixture clock.
    The terminal filter is a bounded surrogate until measured on a first article.
    """

    def __init__(self, tau_ms=20):
        self.tau_ms = tau_ms
        self.last = {}
        self.elapsed_ms = 0

    def read(self, optical, *, supervised, broken=None, line_resistances=None):
        states, samples = {}, {}
        line_resistances = line_resistances or {}
        for station, beams in optical.items():
            states[station], samples[station] = {}, {}
            for name, signal in beams.items():
                key = (station, name)
                opened = key == broken
                if not supervised:
                    states[station][name] = "dark" if opened else signal
                    continue
                circuit = Channel(cable_ohms=line_resistances.get(key, 0))
                target = circuit.voltage(signal, "open" if opened else None)
                start = self.last.get(key, 0.0)
                codes = []
                for t in range(0, 101, 5):
                    volts = target + (start - target) * exp(-t / self.tau_ms)
                    codes.append(round(volts * ADC_MAX / ADC_FS))
                self.last[key] = volts
                samples[station][name] = codes
                tail = {decode(code) for code in codes[-6:]}
                states[station][name] = tail.pop() if len(tail) == 1 else "fault"
        self.elapsed_ms += 100
        return states, samples if supervised else None
