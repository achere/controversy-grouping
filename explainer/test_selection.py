import copy
import json
import unittest

import dataset
import selection


def minimal():
    """A well-formed selection (format only: the profile is check.py's job)."""
    return {
        "source": {"kind": "postgres", "bg_rmpm_id": 7},
        "wording": {"record": "controversy", "records": "controversies",
                    "subject": "Acme", "grouped_by": "our team"},
        "events": [{"key": "spill", "name": "Oil spill", "color_slot": 1},
                   {"key": "pay", "name": "CEO pay", "color_slot": 2}],
        "records": [{"id": 1, "event": "spill", "label": "Spill"},
                    {"id": 2, "event": "spill", "label": "Leak"},
                    {"id": 3, "event": "pay", "label": "Bonus"}],
        "roles": {"problem": "spill", "trap": "pay", "under_merge": "pay",
                  "compare": {"anchor": 1, "close": 2, "far": 3}},
    }


class ProblemsTest(unittest.TestCase):
    def test_minimal_selection_has_no_problems(self):
        self.assertEqual(selection.problems(minimal()), [])

    def test_hlgd_selection_has_no_problems(self):
        sel = json.loads((dataset.folder("hlgd") / "selection.json").read_text())
        self.assertEqual(selection.problems(sel), [])

    def broken(self, mutate, fragment):
        sel = copy.deepcopy(minimal())
        mutate(sel)
        found = selection.problems(sel)
        self.assertTrue(any(fragment in p for p in found), f"{fragment!r} not in {found}")

    def test_missing_top_level_key(self):
        self.broken(lambda s: s.pop("roles"), "roles")

    def test_unknown_source_kind(self):
        self.broken(lambda s: s["source"].update(kind="csv"), "source.kind")

    def test_postgres_source_needs_an_integer_business_group(self):
        self.broken(lambda s: s["source"].update(bg_rmpm_id="7"), "bg_rmpm_id")

    def test_required_wording_key_missing(self):
        self.broken(lambda s: s["wording"].pop("grouped_by"), "wording.grouped_by")

    def test_unknown_wording_key(self):
        self.broken(lambda s: s["wording"].update(farr_reason="x"), "wording.farr_reason")

    def test_duplicate_event_key(self):
        self.broken(lambda s: s["events"].append({"key": "pay", "name": "Again", "color_slot": 3}), "duplicate event")

    def test_duplicate_record_id(self):
        self.broken(lambda s: s["records"].append({"id": 3, "event": "pay", "label": "x"}), "duplicate record id 3")

    def test_record_with_unknown_event(self):
        self.broken(lambda s: s["records"][0].update(event="fire"), "unknown event 'fire'")

    def test_role_names_unknown_event(self):
        self.broken(lambda s: s["roles"].update(trap="fire"), "roles.trap")

    def test_compare_names_unknown_record(self):
        self.broken(lambda s: s["roles"]["compare"].update(far=99), "roles.compare.far")

    def test_discussion_must_be_two_known_records(self):
        self.broken(lambda s: s["roles"].update(discussion=[1]), "roles.discussion")


if __name__ == "__main__":
    unittest.main()
