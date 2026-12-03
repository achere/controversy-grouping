import unittest
from pathlib import Path

import dataset


class FolderTest(unittest.TestCase):
    def test_a_valid_name_is_a_folder_under_datasets(self):
        self.assertEqual(dataset.folder("acme_2"), Path(dataset.__file__).resolve().parent / "datasets" / "acme_2")

    def test_names_that_cannot_be_part_of_a_schema_name_are_refused(self):
        for bad in ("", "Acme", "a-b", "../hlgd", "a b", "a.b"):
            with self.subTest(name=bad), self.assertRaises(ValueError):
                dataset.folder(bad)

    def test_scratch_schema_is_prefixed(self):
        self.assertEqual(dataset.scratch_schema("acme"), "explainer_acme")

    def test_scratch_schema_refuses_a_bad_name(self):
        with self.assertRaises(ValueError):
            dataset.scratch_schema("Acme; DROP")


if __name__ == "__main__":
    unittest.main()
