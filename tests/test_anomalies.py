"""Anomalies on the log side: unlogged statement charges added in bulk, and an amount difference shown for reference
only (the entry keeps what you logged; no button changes it). Synthetic data only. The fixture's October statements:
GROCER #1 -$450.00 on the 5th and MYSTERY SHOP -$30.00 on the 9th (Visa), FIBERNET -$70.99 on the 13th."""
import re
from datetime import date

from checksum.store import Store
from tests.test_log import LogBase


class TestAnomalies(LogBase):
    def finding(self, text):
        """The fingerprint of the unlogged charge whose card mentions text."""
        html = self.get("/reconcile", month="2026-10")[1]
        for fp, body in re.findall(r'<section class="card issue" id="f-([0-9a-f]+)">(.*?)</section>', html, re.S):
            if text in body:
                return fp, body
        self.fail(f"no unlogged charge mentions {text!r}")

    def test_an_amount_difference_is_for_reference_only(self):
        with Store(self.db) as st:
            st.add_log_entry(date(2026, 10, 13), -7000, "Fibernet", "Utilities")
        html = self.get("/reconcile", month="2026-10")[1]
        self.assertIn("Logged at a different amount (1): you logged\n    $0.99 less than was charged", html)
        self.assertNotIn("Use the statement", html)
        self.assertNotIn('id="f-', html.split("<h2>For reference</h2>")[1])  # nothing to decide there
        self.assertIn("charged -$70.99", self.get("/log", month="2026-10")[1])  # the log shows it as matched
        self.assertEqual(self.entries()[0]["amount_cents"], -7000)

    def test_add_checked_statement_charges(self):
        with Store(self.db) as st:
            st.add_log_entry(date(2026, 10, 13), -7099, "Fibernet", "Utilities")
        self.assertIn("Add checked to log", self.get("/reconcile", month="2026-10")[1])
        grocer, body = self.finding("GROCER #1")
        self.assertIn('form="add-all" name="fp"', body)
        shop, _ = self.finding("MYSTERY SHOP")
        r = self.post("/reconcile/add-to-log", {"month": "2026-10", "fp": [grocer, shop]})
        self.assertIn("Added+2+charges+to+your+log", r.headers["Location"])
        got = {e["vendor"]: (e["entry_date"], e["amount_cents"], e["category"]) for e in self.entries()}
        self.assertEqual(got["Grocer"], ("2026-10-05", -45000, "Groceries"))  # its merchant's category
        self.assertEqual(got["Mystery Shop"][:2], ("2026-10-09", -3000))
        html = self.get("/reconcile", month="2026-10")[1]
        self.assertNotIn(f'id="f-{shop}"', html)  # matched now
