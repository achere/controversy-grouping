import math
import signal
import unittest

from layout import mds_positions, pack, place


def dist(p, q):
    return math.hypot(p[0] - q[0], p[1] - q[1])


class MdsPositionsTest(unittest.TestCase):
    SIM = [[1.0, 0.9, 0.2, 0.25],
           [0.9, 1.0, 0.2, 0.2],
           [0.2, 0.2, 1.0, 0.85],
           [0.25, 0.2, 0.85, 1.0]]

    def test_similar_headlines_sit_closer_than_dissimilar_ones(self):
        p = mds_positions(self.SIM)
        self.assertLess(dist(p[0], p[1]), dist(p[0], p[2]))
        self.assertLess(dist(p[2], p[3]), dist(p[1], p[3]))

    def test_positions_fill_the_unit_box(self):
        p = mds_positions(self.SIM)
        xs, ys = [q[0] for q in p], [q[1] for q in p]
        self.assertAlmostEqual(min(xs), 0.0)
        self.assertAlmostEqual(max(xs), 1.0)
        self.assertAlmostEqual(min(ys), 0.0)
        self.assertAlmostEqual(max(ys), 1.0)


class PlaceTest(unittest.TestCase):
    # Two events whose headlines are close in meaning (a: 0,1,2; b: 3,4), one far event (c: 5).
    SIM = [[1.0, 0.85, 0.85, 0.75, 0.75, 0.2],
           [0.85, 1.0, 0.85, 0.75, 0.75, 0.2],
           [0.85, 0.85, 1.0, 0.75, 0.75, 0.2],
           [0.75, 0.75, 0.75, 1.0, 0.85, 0.2],
           [0.75, 0.75, 0.75, 0.85, 1.0, 0.2],
           [0.2, 0.2, 0.2, 0.2, 0.2, 1.0]]
    EVENTS = ["a", "a", "a", "b", "b", "c"]

    def test_an_events_headlines_share_one_column(self):
        p = place(self.SIM, self.EVENTS)
        self.assertEqual(len({p[i][0] for i in (0, 1, 2)}), 1)
        self.assertEqual(len({p[i][0] for i in (3, 4)}), 1)

    def test_packing_finishes_when_rounding_leaves_a_gap_under_one_label(self):
        # Regression: from y = 0.5066785040252987, stacking by h = 0.06 left a gap of
        # 0.05999999999999994 < h, so the packer re-hit the same clash forever.
        signal.signal(signal.SIGALRM, lambda *_: (_ for _ in ()).throw(TimeoutError("pack() hung")))
        signal.alarm(5)
        try:
            p = pack([(0.5, 0.5066785040252987)] * 3, (0.4, 0.06))
        finally:
            signal.alarm(0)
        self.assertEqual(len(p), 3)
        self.assertAlmostEqual(p[2][1] - p[0][1], 0.12)

    def test_headlines_a_grouping_keeps_together_sit_next_to_each_other(self):
        # Whatever the default order, one of these splits of event a would put the
        # odd one out between the pair; the outline of the pair would then cover it.
        for pair, odd in (((0, 2), 1), ((0, 1), 2), ((1, 2), 0)):
            groups = [0] * 6
            groups[odd] = 1
            groups[3], groups[4], groups[5] = 2, 2, 3
            p = place(self.SIM, self.EVENTS, [(1, groups)])
            lo, hi = sorted(p[i][1] for i in pair)
            self.assertFalse(lo < p[odd][1] < hi, (pair, odd, p))

    def test_a_heavier_grouping_wins_the_order(self):
        light = [0, 1, 0, 2, 2, 3]   # wants 1 outside 0..2
        heavy = [0, 0, 1, 2, 2, 3]   # wants 2 outside 0..1
        p = place(self.SIM, self.EVENTS, [(1, light), (1, light), (5, heavy)])
        lo, hi = sorted((p[0][1], p[1][1]))
        self.assertFalse(lo < p[2][1] < hi, p)

    def test_neighbouring_events_do_not_interleave(self):
        p = place(self.SIM, self.EVENTS)
        a = sorted(p[i][1] for i in (0, 1, 2))
        b = sorted(p[i][1] for i in (3, 4))
        self.assertTrue(a[-1] < b[0] or b[-1] < a[0], (a, b))


if __name__ == "__main__":
    unittest.main()
