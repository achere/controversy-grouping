import unittest

from grid import (BuildCheckError, check_compare, check_presets, examples, find_trap, grid_values,
                  pick_presets, renumber)


def run(t, r, over, recall):
    return {"t": t, "r": r, "score": {"over_merged_pairs": over, "recall": recall}}


class GridValuesTest(unittest.TestCase):
    def test_runs_from_above_the_max_down_to_the_5th_percentile(self):
        # Off-diagonal sims 0.5, 0.7, 0.9. 5th percentile (linear) = 0.5 + 0.1*0.2 = 0.52;
        # hi = 0.9 + 0.01 = 0.91; 4 evenly spaced steps: 0.91, 0.78, 0.65, 0.52.
        sim = [[1.0, 0.5, 0.7],
               [0.5, 1.0, 0.9],
               [0.7, 0.9, 1.0]]
        self.assertEqual(grid_values(sim, 4), [0.91, 0.78, 0.65, 0.52])

    def test_values_are_rounded_to_half_hundredths(self):
        # Off-diagonal sims: one 0.4, five 0.8. 5th percentile: position 0.25 -> 0.4 + 0.25*0.4 = 0.50;
        # hi = 0.81. linspace(0.81, 0.50, 4) = 0.81, 0.7067, 0.6033, 0.50 -> 0.81, 0.705, 0.605, 0.5.
        sim = [[1.0, 0.4, 0.8, 0.8],
               [0.4, 1.0, 0.8, 0.8],
               [0.8, 0.8, 1.0, 0.8],
               [0.8, 0.8, 0.8, 1.0]]
        self.assertEqual(grid_values(sim, 4), [0.81, 0.705, 0.605, 0.5])


class RenumberTest(unittest.TestCase):
    def test_first_appearance_order_and_unassigned_get_their_own_group(self):
        self.assertEqual(renumber([17, 5, 17, None, 5, 9]), [0, 1, 0, 2, 1, 3])


class PresetsTest(unittest.TestCase):
    # 3x3 grid, centre (1, 1).
    RUNS = [
        run(0, 0, 0, 0.0), run(0, 1, 0, 0.1), run(0, 2, 0, 0.4),
        run(1, 0, 0, 0.1), run(1, 1, 0, 0.6), run(1, 2, 2, 1.0),
        run(2, 0, 0, 0.6), run(2, 1, 1, 1.0), run(2, 2, 5, 1.0),
    ]

    def test_balanced_is_highest_recall_with_no_wrong_merges_nearest_centre(self):
        # recall 0.6 with 0 over at (1,1) and (2,0); (1,1) is the centre.
        self.assertEqual(pick_presets(self.RUNS, 3)["balanced"], (1, 1))

    def test_strict_is_lowest_nonzero_recall_with_no_wrong_merges(self):
        # recall 0.1 at (0,1) and (1,0): both at distance 1 from centre -> lower t wins.
        self.assertEqual(pick_presets(self.RUNS, 3)["strict"], (0, 1))

    def test_loose_is_full_recall_with_fewest_wrong_merges(self):
        self.assertEqual(pick_presets(self.RUNS, 3)["loose"], (2, 1))

    def test_no_full_recall_run_is_a_build_error(self):
        runs = [r for r in self.RUNS if r["score"]["recall"] < 1.0]
        with self.assertRaises(BuildCheckError):
            pick_presets(runs, 3)


class CheckPresetsTest(unittest.TestCase):
    def by_key(self, runs):
        return {(r["t"], r["r"]): r for r in runs}

    def test_accepts_a_real_trade_off(self):
        runs = self.by_key([run(0, 0, 0, 0.2), run(1, 1, 0, 0.6), run(2, 2, 1, 1.0)])
        check_presets(runs, {"strict": (0, 0), "balanced": (1, 1), "loose": (2, 2)})

    def test_rejects_loose_without_wrong_merges(self):
        runs = self.by_key([run(0, 0, 0, 0.2), run(1, 1, 0, 0.6), run(2, 2, 0, 1.0)])
        with self.assertRaises(BuildCheckError):
            check_presets(runs, {"strict": (0, 0), "balanced": (1, 1), "loose": (2, 2)})

    def test_rejects_strict_as_good_as_balanced(self):
        runs = self.by_key([run(0, 0, 0, 0.6), run(1, 1, 0, 0.6), run(2, 2, 1, 1.0)])
        with self.assertRaises(BuildCheckError):
            check_presets(runs, {"strict": (0, 0), "balanced": (1, 1), "loose": (2, 2)})


EVENTS = ["violated", "apology", "livestream", "pay"]
# headline index -> event
HEADLINE_EVENTS = ["violated", "violated", "apology", "apology", "livestream", "pay", "pay"]


class CheckCompareTest(unittest.TestCase):
    # Build check 6: the threshold slide's line sits at Balanced; the close pair
    # must pass it and the far pair must stay below every preset's line.
    THR = {"strict": 0.85, "balanced": 0.69, "loose": 0.65}

    def test_accepts_close_above_balanced_and_far_below_all(self):
        check_compare(0.879, 0.580, self.THR, close_linked=True)

    def test_rejects_close_pair_that_passes_the_line_but_is_not_linked(self):
        # KNN_K can drop a pair that passes the threshold; slide 4 would still call it linked.
        with self.assertRaisesRegex(BuildCheckError, "check 6.*not an edge"):
            check_compare(0.879, 0.580, self.THR, close_linked=False)

    def test_rejects_close_at_or_below_balanced(self):
        with self.assertRaisesRegex(BuildCheckError, "check 6.*close"):
            check_compare(0.69, 0.58, self.THR, close_linked=True)

    def test_rejects_far_between_loose_and_balanced(self):
        # The old far pair (pay vs regulation, 0.683 vs 0.65 loose) would cross the line at Loose.
        with self.assertRaisesRegex(BuildCheckError, "check 6.*far"):
            check_compare(0.879, 0.683, {"strict": 0.85, "balanced": 0.69, "loose": 0.65}, close_linked=True)

    def test_far_is_judged_against_the_lowest_preset_line_whichever_it_is(self):
        with self.assertRaisesRegex(BuildCheckError, "check 6.*far"):
            check_compare(0.9, 0.62, {"strict": 0.85, "balanced": 0.69, "loose": 0.7, "x": 0.6}, close_linked=True)


class TrapTest(unittest.TestCase):
    def test_finds_a_run_that_merges_apology_with_livestream(self):
        runs = [{"t": 0, "r": 0, "groups": [0, 0, 1, 1, 2, 3, 3]},
                {"t": 1, "r": 0, "groups": [0, 0, 1, 1, 1, 3, 3]}]
        self.assertEqual(find_trap(runs, HEADLINE_EVENTS, "apology", "livestream"), (1, 0))

    def test_no_such_run_is_none(self):
        runs = [{"t": 0, "r": 0, "groups": [0, 0, 1, 1, 2, 3, 3]}]
        self.assertIsNone(find_trap(runs, HEADLINE_EVENTS, "apology", "livestream"))


class ExamplesTest(unittest.TestCase):
    def test_over_merge_prefers_the_apology_livestream_group(self):
        # Group 0 mixes violated+pay (2*2 = 4 over pairs); group 1 mixes apology+livestream (2*1 = 2).
        loose = {"groups": [0, 0, 1, 1, 1, 0, 0]}
        strict = {"groups": [0, 1, 2, 2, 3, 4, 4]}
        got = examples(loose, strict, EVENTS, HEADLINE_EVENTS)
        self.assertEqual(got["over_merge"], {"preset": "loose", "events": ["apology", "livestream"]})

    def test_over_merge_falls_back_to_the_most_over_merged_group(self):
        loose = {"groups": [0, 0, 1, 1, 2, 0, 0]}
        strict = {"groups": [0, 1, 2, 2, 3, 4, 4]}
        got = examples(loose, strict, EVENTS, HEADLINE_EVENTS)
        self.assertEqual(got["over_merge"], {"preset": "loose", "events": ["violated", "pay"]})

    def test_under_merge_is_the_event_with_most_missed_pairs_first_listed_on_ties(self):
        # Strict splits violated (1 missed pair) and pay (1 missed pair): violated is listed first.
        loose = {"groups": [0, 0, 1, 1, 1, 0, 0]}
        strict = {"groups": [0, 1, 2, 2, 3, 4, 5]}
        got = examples(loose, strict, EVENTS, HEADLINE_EVENTS)
        self.assertEqual(got["under_merge"], {"preset": "strict", "event": "violated"})

    def test_under_merge_takes_the_preferred_event_when_it_ties_for_most_missed(self):
        loose = {"groups": [0, 0, 1, 1, 1, 0, 0]}
        strict = {"groups": [0, 1, 2, 2, 3, 4, 5]}
        got = examples(loose, strict, EVENTS, HEADLINE_EVENTS, prefer_under="pay")
        self.assertEqual(got["under_merge"], {"preset": "strict", "event": "pay"})

    def test_under_merge_ignores_a_preferred_event_that_misses_fewer_pairs(self):
        # Strict keeps pay together: preferring it must not show an event that is not split.
        loose = {"groups": [0, 0, 1, 1, 1, 0, 0]}
        strict = {"groups": [0, 1, 2, 2, 3, 4, 4]}
        got = examples(loose, strict, EVENTS, HEADLINE_EVENTS, prefer_under="pay")
        self.assertEqual(got["under_merge"], {"preset": "strict", "event": "violated"})


if __name__ == "__main__":
    unittest.main()
