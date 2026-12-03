import copy
import unittest

import numpy as np

import check

# 15 records in 7 events with the HLGD shape: sizes 3, 2, 3, 3, 2, 1, 1.
EVENTS = [("spill", 3), ("probe", 2), ("bonus", 3), ("fine", 3), ("strike", 2), ("recall", 1), ("lawsuit", 1)]


def good():
    """A selection, its source rows and a similarity matrix that pass every rule."""
    records, rid = [], 100
    for key, n in EVENTS:
        for _ in range(n):
            rid += 1
            records.append({"id": rid, "event": key, "label": f"{key} {rid}"})
    sel = {
        "source": {"kind": "postgres", "bg_rmpm_id": 7},
        "wording": {"record": "controversy", "records": "controversies", "subject": "Acme", "grouped_by": "our team"},
        "events": [{"key": k, "name": k.title(), "color_slot": i} for i, (k, _) in enumerate(EVENTS)],
        "records": records,
        # spill = 101-103, probe = 104-105, bonus = 106-108
        "roles": {"problem": "spill", "trap": "probe", "under_merge": "bonus",
                  "compare": {"anchor": 101, "close": 102, "far": 106}},
    }
    rows = {r["id"]: {"bg_rmpm_id": 7, "title": f"Acme title {r['id']}", "bg_rmpm_name": "ACME CORP",
                      "embedded": True} for r in records}
    ev = [r["event"] for r in records]
    sim = np.full((15, 15), 0.30)
    for i in range(15):
        for j in range(15):
            if ev[i] == ev[j]:
                sim[i, j] = 0.90
            elif {ev[i], ev[j]} == {"spill", "probe"}:
                sim[i, j] = 0.75
    sim[6, 8] = sim[8, 6] = 0.60  # bonus: its weakest pair is below spill's
    np.fill_diagonal(sim, 1.0)
    return sel, rows, sim


def run(sel, rows, sim, panel=None):
    return check.profile(sel, rows, sim, panel_groups=panel)


class ProfileTest(unittest.TestCase):
    def assertFails(self, result, fragment):
        self.assertTrue(any(fragment in f for f in result.failures), f"{fragment!r} not in {result.failures}")

    def test_good_selection_passes_without_warnings(self):
        r = run(*good())
        self.assertEqual((r.failures, r.warnings), ([], []))

    def test_format_problems_are_failures(self):
        sel, rows, sim = good()
        del sel["roles"]
        self.assertFails(run(sel, rows, sim), "lacks roles")

    def test_missing_id_in_source(self):
        sel, rows, sim = good()
        del rows[105]
        self.assertFails(run(sel, rows, sim), "105 is not in the source")

    def test_record_in_another_business_group(self):
        sel, rows, sim = good()
        rows[105]["bg_rmpm_id"] = 8
        self.assertFails(run(sel, rows, sim), "105 is in business group 8")

    def test_record_without_embedding(self):
        sel, rows, sim = good()
        rows[105]["embedded"] = False
        self.assertFails(run(sel, rows, sim), "105 has no embedding")

    def test_event_sizes_must_match_the_shape(self):
        sel, rows, sim = good()
        sel["records"][14]["event"] = "recall"  # recall 2, lawsuit 0
        self.assertFails(run(sel, rows, sim), "event sizes")

    def test_colour_slots_each_once(self):
        sel, rows, sim = good()
        sel["events"][6]["color_slot"] = 1
        self.assertFails(run(sel, rows, sim), "colour slots")

    def test_trap_must_have_two_records(self):
        sel, rows, sim = good()
        sel["roles"]["trap"] = "fine"  # fine has 3 records
        self.assertFails(run(sel, rows, sim), "roles.trap")

    def test_roles_must_be_different_events(self):
        sel, rows, sim = good()
        sel["roles"]["under_merge"] = "spill"
        self.assertFails(run(sel, rows, sim), "different events")

    def test_close_must_share_the_anchor_event(self):
        sel, rows, sim = good()
        sel["roles"]["compare"]["close"] = 104
        self.assertFails(run(sel, rows, sim), "compare.close")

    def test_far_must_be_another_event(self):
        sel, rows, sim = good()
        sel["roles"]["compare"]["far"] = 103
        self.assertFails(run(sel, rows, sim), "compare.far")

    def test_anchor_must_be_nearer_close_than_far(self):
        sel, rows, sim = good()
        sim[0, 5] = sim[5, 0] = 0.95  # anchor 101 vs far 106
        self.assertFails(run(sel, rows, sim), "more similar to its far")

    def test_label_too_long(self):
        sel, rows, sim = good()
        sel["records"][3]["label"] = "x" * 31
        self.assertFails(run(sel, rows, sim), "label of 104")

    def test_compare_title_too_long_after_stripping(self):
        sel, rows, sim = good()
        rows[106]["title"] = "Acme " + "y" * 66  # 66 once "Acme" is stripped
        self.assertFails(run(sel, rows, sim), "title of 106")

    def test_compare_title_fits_once_the_company_is_stripped(self):
        sel, rows, sim = good()
        rows[106]["title"] = "Acme Corp " + "y" * 65
        self.assertEqual(run(sel, rows, sim).failures, [])

    def test_problem_title_too_long_for_slide_2(self):
        sel, rows, sim = good()
        rows[103]["title"] = "Acme " + "y" * 86  # 91 characters: slide 2 quotes the full title
        self.assertFails(run(sel, rows, sim), "title of 103")

    def test_problem_title_at_the_limit_fits(self):
        sel, rows, sim = good()
        rows[103]["title"] = "Acme " + "y" * 85
        self.assertEqual(run(sel, rows, sim).failures, [])

    def test_quoted_title_with_a_knob_like_number(self):
        sel, rows, sim = good()
        rows[103]["title"] = "Acme fined 0.5% of revenue"  # a problem-event record: slide 2 quotes it
        self.assertFails(run(sel, rows, sim), "0.5")

    def test_unquoted_title_may_have_such_a_number(self):
        sel, rows, sim = good()
        rows[110]["title"] = "Acme fined 0.5% of revenue"  # fine: not quoted on a slide
        self.assertEqual(run(sel, rows, sim).failures, [])

    def test_discussion_is_refused_for_postgres(self):
        sel, rows, sim = good()
        sel["roles"]["discussion"] = [109, 110]
        self.assertFails(run(sel, rows, sim), "discussion")

    def test_hlgd_events_must_match_the_panel(self):
        sel, rows, sim = good()
        sel["source"] = {"kind": "hlgd"}
        for r in rows.values():
            r["bg_rmpm_id"] = 1
        panel = {r["id"]: r["event"] for r in sel["records"]}
        self.assertEqual(run(sel, rows, sim, panel).failures, [])
        panel[103] = "probe"  # the panel put 103 with the probe records
        self.assertFails(run(sel, rows, sim, panel), "panel")

    def test_warns_when_another_event_is_nearer_the_problem_than_the_trap(self):
        sel, rows, sim = good()
        for i in range(3):
            for j in range(8, 11):  # spill vs fine
                sim[i, j] = sim[j, i] = 0.85
        r = run(sel, rows, sim)
        self.assertEqual(r.failures, [])
        self.assertTrue(any("fine" in w and "nearer" in w for w in r.warnings), r.warnings)

    def test_warns_when_the_under_merge_event_is_tighter_than_the_problem(self):
        sel, rows, sim = good()
        sim[6, 8] = sim[8, 6] = 0.90
        sim[0, 2] = sim[2, 0] = 0.70
        r = run(sel, rows, sim)
        self.assertEqual(r.failures, [])
        self.assertTrue(any("under-merge" in w for w in r.warnings), r.warnings)


class NearestTest(unittest.TestCase):
    def test_nearest_record_in_another_event(self):
        sel, rows, sim = good()
        sim[13, 0] = sim[0, 13] = 0.95  # recall (114) is the nearest other-event record to 101
        near = check.nearest_other(sel, sim)
        self.assertEqual(near[101], (114, 0.95))
        self.assertEqual(near[104][0] in (101, 102, 103), True)


if __name__ == "__main__":
    unittest.main()
