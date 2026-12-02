import math
import unittest

from layout import mds_positions, separate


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


class SeparateTest(unittest.TestCase):
    def overlaps(self, p, q, box):
        return abs(p[0] - q[0]) < box[0] and abs(p[1] - q[1]) < box[1]

    def test_overlapping_label_boxes_are_pushed_apart(self):
        box = (0.2, 0.06)
        pts = separate([(0.5, 0.5), (0.52, 0.51), (0.9, 0.1)], box)
        for i in range(len(pts)):
            for j in range(i + 1, len(pts)):
                self.assertFalse(self.overlaps(pts[i], pts[j], box), (i, j, pts))

    def test_points_that_do_not_overlap_stay_put(self):
        pts = [(0.1, 0.1), (0.9, 0.9)]
        self.assertEqual(separate(pts, (0.2, 0.06)), pts)

    def test_points_stay_inside_the_unit_box(self):
        pts = separate([(0.0, 0.0), (0.01, 0.0), (0.0, 0.01)], (0.2, 0.06))
        for x, y in pts:
            self.assertTrue(0.0 <= x <= 1.0 and 0.0 <= y <= 1.0, pts)


if __name__ == "__main__":
    unittest.main()
