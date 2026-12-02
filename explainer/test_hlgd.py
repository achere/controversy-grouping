import unittest

from hlgd import facebook_rows, panel_agreement


def rec(tl, headline, group, url="https://www.example.com/a", date="2018-05-22"):
    r = {"timeline_idx": tl, "headline": headline, "date": date, "url": url,
         "global_group": group}
    for k in range(1, 6):
        r[f"annot_{k}_group"] = str(group)
    return r


class PanelAgreementTest(unittest.TestCase):
    def test_counts_people_who_put_both_headlines_in_one_group(self):
        a = {"annotations": ["76", "101", "71", "66", "93"]}
        b = {"annotations": ["78", "105", "71", "68", "97"]}
        self.assertEqual(panel_agreement(a, b), (1, 5))

    def test_group_ids_are_compared_per_person_not_across_people(self):
        # Person 1 uses id "7" for a group person 2 calls "8": no agreement across them.
        a = {"annotations": ["7", "8"]}
        b = {"annotations": ["8", "7"]}
        self.assertEqual(panel_agreement(a, b), (0, 2))


class FacebookRowsTest(unittest.TestCase):
    RECORDS = [
        rec(0, "Equifax says Facebook-style breach hit 143M", 1),           # wrong timeline
        rec(8, "France fines Google nearly $57 million", 2),                 # no Facebook/Zuckerberg
        rec(8, "Facebook's Zuckerberg to apologise to EU lawmakers", 3,
            url="https://www.reuters.com/article/x"),
        rec(8, "EU parliament demands ZUCKERBERG answer questions", 4,
            url="https://edition.cnn.com/2018/x"),
    ]

    def test_keeps_only_facebook_headlines_of_timeline_8(self):
        got = [r["headline"] for r in facebook_rows(self.RECORDS)]
        self.assertEqual(got, ["Facebook's Zuckerberg to apologise to EU lawmakers",
                               "EU parliament demands ZUCKERBERG answer questions"])

    def test_id_is_one_based_position_in_the_release_file(self):
        self.assertEqual([r["id"] for r in facebook_rows(self.RECORDS)], [3, 4])

    def test_outlet_is_host_without_www(self):
        self.assertEqual([r["outlet"] for r in facebook_rows(self.RECORDS)],
                         ["reuters.com", "edition.cnn.com"])

    def test_keeps_consensus_group_and_annotations(self):
        r = facebook_rows(self.RECORDS)[0]
        self.assertEqual(r["global_group"], 3)
        self.assertEqual(r["annotations"], ["3", "3", "3", "3", "3"])


if __name__ == "__main__":
    unittest.main()
