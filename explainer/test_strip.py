import unittest

from strip import clean, content_hash, parse_input_version


class CleanTest(unittest.TestCase):
    # The Go stripper's own acceptance cases (ingest/internal/embed/stripper_test.go),
    # plus the Facebook forms the demo relies on.
    CASES = [
        ("TESLA INC", "Tesla recalled 2M cars", "recalled 2M cars"),
        ("TESLA INC", "Tesla, Inc. announced a recall", "announced a recall"),
        ("TESLA INC", "Tesla's Autopilot probe", "Autopilot probe"),
        ("TESLA INC", "Tesla’s Autopilot probe", "Autopilot probe"),
        ("GENERAL MOTORS", "the general mood soured", "the general mood soured"),
        ("GENERAL MOTORS", "General Motors faces a probe", "faces a probe"),
        ("THE CO", "the company issued a statement", "the company issued a statement"),
        ("", "Acme did X", "Acme did X"),
        ("FACEBOOK INC", "Facebook's Zuckerberg to apologise to EU lawmakers over data leak",
         "Zuckerberg to apologise to EU lawmakers over data leak"),
        ("FACEBOOK INC", "Mark Zuckerberg's Call to Regulate Facebook, Explained",
         "Mark Zuckerberg's Call to Regulate , Explained"),
        ("FACEBOOK INC", "EU parliament demands Zuckerberg answer questions in person",
         "EU parliament demands Zuckerberg answer questions in person"),
    ]

    def test_matches_go_stripper(self):
        for name, text, want in self.CASES:
            with self.subTest(name=name, text=text):
                self.assertEqual(clean(text, name), want)


class ContentHashTest(unittest.TestCase):
    def test_matches_go_content_hash(self):
        # Expected value from: printf '1\0gemini-embedding-001\01536\0<text>\n\n' | shasum -a 256
        got = content_hash("1", "gemini-embedding-001", 1536,
                           "Zuckerberg to apologise to EU lawmakers over data leak\n\n")
        self.assertEqual(got, "2832c6516c8bfeb1ea419f219ff6b6930e4d26e3d3da20e7b76879d47f411af1")

    def test_parses_input_version_constant(self):
        src = 'package embed\n\n// note\nconst inputVersion = "7"\n\ntype record struct {}\n'
        self.assertEqual(parse_input_version(src), "7")

    def test_missing_input_version_is_an_error(self):
        with self.assertRaises(ValueError):
            parse_input_version("package embed\n")


if __name__ == "__main__":
    unittest.main()
