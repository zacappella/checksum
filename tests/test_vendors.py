"""Vendor names normalized like categories: suggestions, merging (Checksum entries renamed, spreadsheet rows read
under the merged name), keeping, undo, and the log form following merges. Synthetic data only."""
from collections import Counter
from datetime import date

from checksum import vendors
from checksum.store import Store
from tests.test_log import LogBase


def suggest(counts, decided=()):
    return [(s["vendor"], s["target"], s["why"]) for s in vendors.suggestions(Counter(counts), lambda v: v, set(decided))]


class TestSuggestions(LogBase):
    def test_likely_duplicates(self):
        got = suggest({"Corner Cafe": 9, "Corner Caffe": 1, "Pet Haven": 2, "PetHaven": 8, "Marla's Deli": 5,
                       "Marla's": 1, "Bolt": 3, "Bolt Pay": 1, "Fresh": 2, "Fresh Baked Goods": 1, "Noodle Bar": 4})
        self.assertIn(("Corner Caffe", "Corner Cafe", "looks like a misspelling"), got)
        self.assertIn(("Pet Haven", "PetHaven", "the same apart from punctuation or spaces"), got)
        self.assertIn(("Marla's", "Marla's Deli", '"Marla\'s Deli" starts with "Marla\'s"'), got)
        self.assertEqual(len(got), 3)  # "Bolt" in "Bolt Pay", "Fresh" in "Fresh Baked Goods": too short to say

    def test_decided_ones_arent_suggested(self):
        self.assertEqual(suggest({"Corner Cafe": 9, "Corner Caffe": 1}, decided={"corner caffe"}), [])


class TestMerging(LogBase):
    def setUp(self):
        super().setUp()
        (self.csv / "Oct 2026.csv").write_text("Date,Cost,Merchant,Category,Payment,Notes\n"
                                              "3,4.75,Corner Caffe,Groceries,,\n4,4.75,Corner Cafe,Groceries,,\n"
                                              "11,4.75,Corner Cafe,Groceries,,\n18,4.75,Corner Cafe,Groceries,,\n")
        self.post("/sheet/sync")
        with Store(self.db) as st:
            st.add_log_entry(date(2026, 10, 6), -475, "Corner Caffe", "Groceries")
            st.add_bill("corner caffe", "Groceries", -475, None, "2026-10")

    def test_merge_renames_entries_and_reads_rows_under_the_name(self):
        html = self.get("/categories")[1]
        self.assertIn("Vendors to review", html)
        self.assertIn('<input type="hidden" name="vendor" value="Corner Caffe">', html)
        self.post("/vendors/merge", {"vendor": "Corner Caffe", "target": "Corner Cafe", "action": "merge"})
        with Store(self.db) as st:
            self.assertEqual([e["vendor"] for e in st.log_entries("2026-10")], ["Corner Cafe"])
            self.assertEqual([b["vendor"] for b in st.bills()], ["Corner Cafe"])
            sheet, _, _ = st.recon_inputs()
            self.assertEqual(sorted(s.vendor for s in sheet), ["Corner Cafe"] * 5)
            # the spreadsheet itself isn't changed
            self.assertIn("Corner Caffe", [r[0] for r in st.conn.execute("SELECT vendor FROM sheet_entries")])
        html = self.get("/categories")[1]
        self.assertNotIn("Vendors to review", html)
        self.assertIn("merged into <strong>Corner Cafe</strong>", html)
        vendors_list = self.get("/log", month="2026-10")[1].split('<datalist id="vendors">')[1].split("</datalist>")[0]
        self.assertNotIn("Corner Caffe", vendors_list)
        self.add(vendor="corner caffe", category="Groceries", amount="5")  # typed the old way: stored as the merged name
        self.assertEqual({e["vendor"] for e in self.entries()}, {"Corner Cafe"})

    def test_keep_and_undo(self):
        self.post("/vendors/merge", {"vendor": "Corner Caffe", "action": "keep"})
        html = self.get("/categories")[1]
        self.assertNotIn("Vendors to review", html)
        self.assertIn("kept separate", html)
        self.post("/vendors/merge", {"vendor": "Corner Caffe", "action": "undo"})
        self.assertIn("Vendors to review", self.get("/categories")[1])

    def test_merging_into_itself_is_refused(self):
        r = self.post("/vendors/merge", {"vendor": "Corner Caffe", "target": "corner caffe ", "action": "merge"})
        self.assertEqual(r.status_code, 400)
