"""Variable-length links retain the TA90-A faces and shift every downstream frame along the link axis."""

import math
import numpy as np
from kit import EXITS, FACE_T, LINK_MM, Layout, transform


class Chain:
    def __init__(self, modules, lengths):
        self.standard = Layout(modules, 0, 0)
        self.modules = self.standard.modules
        self.axes = self.standard.axes
        count = sum(k == "link" for k, _ in self.modules)
        if lengths is Ellipsis:
            lengths = [LINK_MM] * count
        if not isinstance(lengths, list) or len(lengths) != count:
            raise ValueError(
                "Supply one link_lengths_mm entry per straight link, in chain order"
            )
        if any(
            type(n) not in (int, float) or not math.isfinite(n) or n <= 2 * FACE_T
            for n in lengths
        ):
            raise ValueError(
                "Each link needs a finite face spacing greater than the combined thickness of its two plates"
            )
        iterator = iter(lengths)
        self.lengths = tuple(
            float(next(iterator)) if k == "link" else None for k, _ in self.modules
        )

    def exit(self, i):
        return (
            EXITS[self.modules[i][0]]
            if self.lengths[i] is None
            else transform(z=self.lengths[i])
        )

    def frames(self, q):
        frames, tip = self.standard.frames(q)
        delta = np.zeros(3)
        for f, length in zip(frames, self.lengths, strict=True):
            f[:3, 3] += delta
            if length is not None:
                delta += (length - LINK_MM) * f[:3, 2]
        tip[:3, 3] += delta
        return frames, tip


def link_family(length):
    return "link" if length == LINK_MM else "link-" + str(length) + "mm"
