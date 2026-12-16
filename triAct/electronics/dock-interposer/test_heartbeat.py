"""Exercise the exact per-iteration timing contract without opening a serial device."""

import time
import unittest
from unittest.mock import patch
from heartbeat import HostHeartbeat


class Bench(unittest.TestCase):
    def setUp(self):
        self.edges = []
        self.device = HostHeartbeat.__new__(HostHeartbeat)
        self.device.fd = -1
        self.device.last = None
        self.device.level = False

        def write(asserted):
            self.device.level = asserted
            self.edges.append(asserted)

        def close():
            self.device.fd = None

        self.device._write = write
        self.device.close = close

    def beat(self, ms, age=0, healthy=True):
        with patch.object(time, "monotonic_ns", return_value=ms * 1000000):
            return self.device.tick(
                healthy=healthy, observation_ns=(ms - age) * 1000000
            )

    def test_one_edge_per_fresh_interval(self):
        self.assertEqual(
            [self.beat(n) for n in (100, 110, 125, 150, 175)],
            [True, False, True, True, True],
        )
        self.assertEqual(self.edges, [True, False, True, False])
        with self.assertRaises(RuntimeError):
            self.beat(175)

    def test_long_gap_cannot_be_replayed(self):
        self.beat(100)
        with self.assertRaises(RuntimeError):
            self.beat(190)
        self.assertIsNone(self.device.fd)

    def test_reject_stale_unhealthy_or_future(self):
        for age, health in ((51, True), (0, False), (-1, True)):
            self.setUp()
            with self.assertRaises(RuntimeError):
                self.beat(200, age, health)
            self.assertFalse(self.edges)


if __name__ == "__main__":
    unittest.main()
