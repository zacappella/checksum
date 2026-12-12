"""The spending log kept in Checksum: storage, reconciling with spreadsheet rows, category guardrails, the Google
Sheets inbox, and Add to log. Synthetic data only."""
from datetime import date

from checksum.store import Store, StoreError
from tests.test_analytics import PagesBase


class LogBase(PagesBase):
    """PagesBase (Checking + Visa, Jul-Oct 2026: GROCER is Groceries, FIBERNET Utilities) with a CSV spending log."""

    def entries(self, month="2026-10"):
        with Store(self.db) as st:
            return [dict(r) for r in st.log_entries(month)]

    def add(self, **form):
        data = dict(date="2026-10-05", amount="450.00", direction="out", vendor="Grocer", category="Groceries")
        data.update(form)
        return self.post("/log/add", data)


class TestStore(LogBase):
    def test_add_update_delete(self):
        with Store(self.db) as st:
            self.assertIsNone(st.setting("log_started"))
            i = st.add_log_entry(date(2026, 10, 20), -1234, "Corner Cafe", "Coffee", "with Sam")
            self.assertEqual(st.setting("log_started"), date.today().isoformat())
            m = st.add_log_entry(date(2026, 10, 17), -5000, "Gym", "Fitness", day_known=False)
            self.assertEqual(st.log_entry(m)["entry_date"], "2026-10-01")  # monthly: dated the 1st
            st.update_log_entry(i, date(2026, 10, 21), -1300, "Corner Cafe", "Coffee")
            self.assertEqual((st.log_entry(i)["amount_cents"], st.log_entry(i)["notes"]), (-1300, None))
            for bad in (dict(amount_cents=0), dict(vendor=" "), dict(category="x" * 41)):
                args = dict(entry_date=date(2026, 10, 1), amount_cents=-100, vendor="V", category=None) | bad
                with self.assertRaises(StoreError):
                    st.add_log_entry(**args)
            st.delete_log_entry(i)
            self.assertIsNone(st.log_entry(i))

    def test_log_entries_reconcile_like_spreadsheet_rows(self):
        with Store(self.db) as st:
            st.add_log_entry(date(2026, 10, 5), -45000, "Grocer", "Groceries")  # matches GROCER #1 on Oct 5
            st.add_log_entry(date(2026, 10, 12), -999, "Cash lunch", "Food")  # in no statement
            sheet, bank, months = st.recon_inputs()
        self.assertEqual(months, [(2026, 10)])
        self.assertEqual([s.key.split("|")[0] for s in sheet], ["log", "log"])
        html = self.get("/log", month="2026-10")[1]
        self.assertIn('<span class="pill ok">matched</span> <span class="muted small">Visa, 2026-10-05</span>', html)
        self.assertIn("not in any statement", html)
        rec = self.get("/reconcile", month="2026-10")[1]
        self.assertIn("Checksum entry</a>", rec)  # log rows are labelled as such on Reconcile


class TestGuardrails(LogBase):
    def test_known_category_and_spelling_variants(self):
        r = self.add(category="groceries")
        self.assertEqual(r.status_code, 302)
        self.assertNotIn("#", r.headers["Location"])  # stays at the top, on the form, for the next entry
        html = self.client.get(r.headers["Location"]).get_data(as_text=True)
        self.assertIn('name="date" value="2026-10-05"', html)  # the date carries over
        self.assertIn('name="vendor" value=""', html)
        self.assertEqual(self.entries()[0]["category"], "Groceries")  # stored as the existing category

    def test_a_new_category_needs_confirming(self):
        html = self.add(category="Grocries").get_data(as_text=True)  # a typo (plurals and case are tidied silently)
        self.assertIn("&ldquo;Grocries&rdquo; isn't one of your categories.", html)
        self.assertIn('name="use" value="Groceries">Use Groceries', html)
        self.assertEqual(self.entries(), [])  # nothing saved yet
        self.add(category="Grocries", use="Groceries")
        self.assertEqual(self.entries()[0]["category"], "Groceries")
        self.add(vendor="Bike shop", category="Cycling", confirm_new="1", amount="80")
        self.assertIn("Cycling", [e["category"] for e in self.entries()])

    def test_empty_category_comes_from_the_vendor(self):
        r = self.add(vendor="Fibernet-Internet Svcs", category="", amount="70.99", date="2026-10-13")
        self.assertIn("from+the+category+you+set+for+this+merchant", r.headers["Location"])
        self.assertEqual(self.entries()[0]["category"], "Utilities")

    def test_vendors_are_suggested_and_checked(self):
        self.add(vendor="Corner Cafe", category="Groceries", amount="5")
        html = self.get("/log", month="2026-10")[1]
        vendors = html.split('<datalist id="vendors">')[1].split("</datalist>")[0]
        self.assertIn('<option value="Corner Cafe">', vendors)  # logged before
        self.assertIn('<option value="Grocer">', vendors)  # a merchant from the statements, never logged
        self.add(vendor="corner cafe ", category="Groceries", amount="6")  # a spelling variant: stored as known
        self.assertEqual([e["vendor"] for e in self.entries()], ["Corner Cafe", "Corner Cafe"])
        html = self.add(vendor="Corner Caffe", category="Groceries", amount="7").get_data(as_text=True)
        self.assertIn("&ldquo;Corner Caffe&rdquo; is close to a vendor you've used.", html)
        self.assertIn('name="use_vendor" value="Corner Cafe"', html)
        self.assertEqual(len(self.entries()), 2)  # not saved yet
        self.add(vendor="Corner Caffe", use_vendor="Corner Cafe", category="Groceries", amount="7")
        self.add(vendor="Corner Caffe", keep_vendor="1", category="Groceries", amount="8")
        self.assertEqual([e["vendor"] for e in self.entries()], ["Corner Cafe"] * 3 + ["Corner Caffe"])
        self.add(vendor="Hardware Barn", category="Groceries", amount="9")  # new and not close to anything: no question
        self.assertIn("Hardware Barn", [e["vendor"] for e in self.entries()])

    def test_day_arrows_move_the_date_without_saving(self):
        html = self.add(date="2026-10-01", shift="-1", amount="", vendor="Typed vendor").get_data(as_text=True)
        self.assertIn('name="date" value="2026-09-30"', html)  # a day back, across the month
        self.assertIn('value="Typed vendor"', html)  # what was typed is kept
        self.assertIn("Spending log <span class=\"muted-h\">September 2026", html)
        self.assertEqual(self.entries("2026-09") + self.entries(), [])  # nothing saved
        self.add()
        e = self.entries()[0]
        html = self.post(f"/log/{e['id']}/edit", dict(date="2026-10-05", shift="1", amount="450.00", direction="out",
                                                      vendor="Grocer", category="Groceries")).get_data(as_text=True)
        self.assertIn('name="date" value="2026-10-06"', html)
        self.assertIn("Edit the entry", html)
        self.assertEqual(self.entries()[0]["entry_date"], "2026-10-05")  # not saved until Save

    def test_form_errors_keep_what_was_typed(self):
        html = self.add(amount="abc", vendor="Typed vendor").get_data(as_text=True)
        self.assertIn("Enter an amount", html)
        self.assertIn('value="Typed vendor"', html)


class TestEditing(LogBase):
    def test_edit_and_delete(self):
        self.add()
        e = self.entries()[0]
        html = self.get(f"/log/{e['id']}/edit")[1]
        self.assertIn("Edit the entry", html)
        self.assertIn('value="450.00"', html)
        self.post(f"/log/{e['id']}/edit", dict(date="2026-10-06", amount="451.00", direction="out", vendor="Grocer",
                                               category="Groceries"))
        self.assertEqual(self.entries()[0]["amount_cents"], -45100)
        self.post(f"/log/{e['id']}/delete")
        self.assertEqual(self.entries(), [])
        self.assertEqual(self.client.get("/log/999/edit").status_code, 404)


class TestInbox(LogBase):
    def setUp(self):
        super().setUp()
        self.add(date="2026-10-20", vendor="Corner Cafe", category="Groceries", amount="12.00")  # logging started
        with Store(self.db) as st:
            st.set_setting("log_started", "2026-10-15")
        (self.csv / "Oct 2026.csv").write_text("Date,Cost,Merchant,Category,Payment,Notes\n"
                                              "3,10.00,Before start,Groceries,,\n"   # before logging started: history
                                              "21,12.00,Corner Cafe,Groceries,,\n"  # same as the app entry on the 20th
                                              "22,30.00,Pizza place,Groceries,,\n"
                                              "23,8.00,Book stall,Bookz,,\n")    # an unknown category
        self.post("/sheet/sync")

    def test_inbox_bring_in_and_duplicates(self):
        html = self.get("/log", month="2026-10")[1]
        inbox = html.split('id="inbox"')[1]
        self.assertNotIn("Before start", inbox)
        self.assertIn("looks like your entry on 2026-10-20", inbox)
        self.assertIn("&ldquo;Bookz&rdquo; is new: create it", inbox)
        with Store(self.db) as st:
            keys = {r["vendor"]: f"{r['tab']}|{r['row_hash']}" for r in st.inbox()}
            entry = st.log_entries("2026-10")[0]["id"]
        # bring in two; the unknown category is skipped until confirmed
        r = self.post("/log/bring-in", {"key": [keys["Pizza place"], keys["Book stall"]], "month": "2026-10"})
        self.assertIn("need+a+category+first", r.headers["Location"])
        self.post("/log/link", {"entry": str(entry), "key": keys["Corner Cafe"], "month": "2026-10"})
        with Store(self.db) as st:
            left = [r["vendor"] for r in st.inbox()]
            sheet, _, _ = st.recon_inputs()
        self.assertEqual(left, ["Book stall"])
        vendors = [s.vendor for s in sheet]
        self.assertEqual(vendors.count("Pizza place"), 1)  # counted once: through its Checksum copy
        self.assertEqual(vendors.count("Corner Cafe"), 1)
        self.post("/log/bring-in", {"key": keys["Book stall"], f"category:{keys['Book stall']}": "Books",
                                    f"confirm:{keys['Book stall']}": "1"})
        with Store(self.db) as st:
            self.assertEqual(st.inbox(), [])
            self.assertIn("Books", [e["category"] for e in st.log_entries("2026-10")])


class TestAddToLog(PagesBase):
    def test_reconcile_offers_add_to_log(self):
        (self.csv / "Oct 2026.csv").write_text("Date,Cost,Merchant,Category,Payment,Notes\n5,450.00,Grocer,Groceries,,\n")
        self.post("/sheet/sync")
        html = self.get("/reconcile", month="2026-10")[1]
        self.assertIn("vendor=Mystery+Shop", html)
        self.assertIn("Add to log</a>", html)
        form = self.get("/log", month="2026-10", date="2026-10-09", amount="30.00", direction="out", vendor="Mystery Shop")[1]
        self.assertIn('value="Mystery Shop"', form)
        self.assertIn('value="2026-10-09"', form)
