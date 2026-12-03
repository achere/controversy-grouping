import json
import re
import unittest

import dataset
import fixture
from demo_schema import validate


class FixtureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hlgd = json.loads((dataset.folder("hlgd") / "demo.json").read_text())
        cls.doc = fixture.make(cls.hlgd)

    def test_is_a_valid_demo(self):
        validate(self.doc)

    def test_has_real_data_wording_and_no_hlgd_only_fields(self):
        self.assertEqual(self.doc["wording"]["records"], "controversies")
        self.assertNotIn("discussion", self.doc)
        self.assertFalse(any("outlet" in h or "date" in h for h in self.doc["headlines"]))
        self.assertFalse(any(re.search(r" \(.*\)$", e["name"]) for e in self.doc["events"]))

    def test_names_no_hlgd_company_or_person(self):
        self.assertIsNone(re.search(r"facebook|zuckerberg|hlgd", json.dumps(self.doc), re.I))

    def test_every_record_has_a_body(self):
        for h in self.doc["headlines"]:
            self.assertTrue(h["model_text"].startswith(h["model_title"] + "\n\n") and
                            len(h["model_text"]) > len(h["model_title"]) + 2, h)

    def test_has_other_embedding_dimensions_than_hlgd(self):
        # So the deck test proves that slide 3's number is not fixed text.
        self.assertNotEqual(self.doc["meta"]["embed_dimensions"], self.hlgd["meta"]["embed_dimensions"])

    def test_keeps_the_pipeline_results(self):
        for k in ("similarity", "grid", "runs", "presets", "compare", "examples", "trap"):
            self.assertEqual(self.doc[k], self.hlgd[k], k)


if __name__ == "__main__":
    unittest.main()
