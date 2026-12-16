import unittest
from proof import decode, stable, challenge, Monitor
from observe import check


def burst(bits):
    d = [696] * 5
    rows = [d + [0]]
    for i, bit in enumerate(bits):
        v = d[:]
        v[i] = 90 if bit else 691
        rows.append(v + [46])
    return rows + [d + [0]]


class OpticalWitness(unittest.TestCase):
    def test_all_32_sensor_words(self):
        for w in range(32):
            b = [(w >> i) & 1 for i in range(5)]
            result = decode(burst(b))[0]
            self.assertEqual(
                result,
                ("4x", "10x", "40x")[b[:3].index(1)]
                if sum(b[:3]) == 1 and b[3:] == [1, 1]
                else None,
            )

    def test_line_faults(self):
        for row, column, value in (
            (0, 1, 1023),
            (0, 3, 0),
            (1, 5, 0),
            (0, 5, 52),
            (2, 0, 91),
            (5, 4, 410),
            (6, 1, 766),
            (3, 5, 280),
        ):
            data = burst([0, 1, 0, 1, 1])
            data[row][column] = value
            self.assertIsNone(decode(data)[0])

    def test_jammed_depth_and_wrong_order(self):
        m = Monitor()
        a = burst([1, 0, 0, 1, 1])
        b = burst([0, 1, 0, 1, 1])
        self.assertIsNone(m.update(a))
        m.update(burst([0, 0, 0, 0, 0]))
        self.assertEqual(m.update(a), "4x")
        self.assertIsNone(m.update(b))
        self.assertIsNone(m.update(a))
        m.update(burst([0, 0, 0, 0, 0]))
        self.assertEqual(m.update(b), "10x")
        broken = burst([0, 0, 0, 0, 0])
        broken[0][3] = 1023
        m.update(broken)
        self.assertIsNone(m.update(b))

    def test_epoch(self):
        m = Monitor()
        off = burst([0, 0, 0, 0, 0])
        on = burst([1, 0, 0, 1, 1])
        m.update(off)
        m.update(off)
        self.assertEqual(m.epoch, 1)
        m.update(on)
        m.update(off)
        self.assertEqual(m.epoch, 2)
        m.update(on)
        m.epoch = 0xFFFFFFFF
        self.assertIsNone(m.update(off))
        self.assertIsNone(m.update(on))
        self.assertTrue(m.exhausted)

    def test_fresh_and_stable(self):
        b = burst([0, 1, 0, 1, 1])
        self.assertIsNone(stable([b, b, burst([1, 0, 0, 1, 1])])[0])
        p = {
            "uid": "12" * 8,
            "seat_epoch": 1,
            "departure": burst([0, 0, 0, 0, 0]),
            "v": "OR1",
            "nonce": "ab" * 8,
            "boot": "cd" * 8,
            "seq": 3,
            "ms": 92,
            "raw": [b, b, b],
            "objective": "10x",
        }
        self.assertTrue(check(p, "ab" * 8, 0.2, "10x")[0])
        for n, t, o in [
            ("ab" * 8, 0.2, "4x"),
            ("ab" * 8, 3, "10x"),
            ("aa" * 8, 0.2, "10x"),
        ]:
            self.assertFalse(check(p, n, t, o)[0])
        self.assertEqual(challenge("OQ1 " + "ab" * 8), "ab" * 8)
        self.assertIsNone(challenge("AX05 10x"))


if __name__ == "__main__":
    unittest.main()
