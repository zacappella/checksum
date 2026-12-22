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
        self.assertIn('<span class="pill low">no statement charge</span>', html)
        rec = self.get("/reconcile", month="2026-10")[1]
        self.assertIn('#add">Cash lunch</a>', rec)  # log rows link to their entry


class TestMonthMenu(LogBase):
    def menu(self, **q):
        return self.get("/log", **q)[1].split('<select name="month"')[1].split("</select>")[0]

    def test_every_month_with_data_and_the_one_shown(self):
        self.add(date="2025-11-05")  # an entry from before the statements, which start in July 2026
        menu = self.menu(month="2026-05")
        self.assertIn('<option value="2026-05" selected>May 2026</option>', menu)  # nothing in it, but between others
        self.assertEqual(menu.count(" selected"), 1)
        for m in ("2025-11", "2026-07", date.today().strftime("%Y-%m")):
            self.assertIn(f'value="{m}"', menu)
        self.assertNotIn('value="2025-10"', menu)
        self.assertLess(menu.index('label="2026"'), menu.index('label="2025"'))  # newest first
        self.assertIn('value="2025-10" selected', self.menu(month="2025-10"))  # reached with the arrow

    def test_same_menu_as_cash_flow(self):
        flow = self.get("/cashflow", month="2026-08")[1].split('<select name="month"')[1].split("</select>")[0]
        self.assertIn('<option value="2026-08" selected>August 2026</option>', flow)
        self.assertIn('<option value="2026-08" selected>August 2026</option>', self.menu(month="2026-08"))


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
        self.assertIn("Edit before adding</a>", html)
        form = self.get("/log", month="2026-10", date="2026-10-09", amount="30.00", direction="out", vendor="Mystery Shop")[1]
        self.assertIn('value="Mystery Shop"', form)
        self.assertIn('value="2026-10-09"', form)


class TestBills(LogBase):
    """Monthly bills. The fixture's internet bill (Fibernet) is charged on the 13th: $69.99 to September, $70.99 in October."""

    def bills_section(self, month):
        html = self.get("/log", month=month)[1]
        return html.split('<section id="bills">')[1].split("</section>")[0] if '<section id="bills">' in html else ""

    def test_repeats_monthly_makes_a_bill_logged_with_a_click(self):
        self.add(date="2026-09-03", vendor="Gym", category="Fees", amount="40.00", monthly="1", repeat="1")
        with Store(self.db) as st:
            (bill,) = st.bills()
            self.assertEqual((bill["vendor"], bill["amount_cents"], bill["day"], bill["started"]), ("Gym", -4000, None, "2026-09"))
        self.assertIn("Logged: Gym.", self.bills_section("2026-09"))
        self.assertNotIn('name="bill"', self.bills_section("2026-09"))  # nothing due: it's logged
        self.assertEqual(self.bills_section("2026-08"), "")  # not due before it started
        oct_ = self.bills_section("2026-10")
        self.assertIn('name="amount:1" value="40.00"', oct_)
        self.assertIn("latest amount", oct_)
        r = self.post("/log/bills", {"month": "2026-10", "bill": "1", "amount:1": "42.50"})
        self.assertIn("Logged+1+bill", r.headers["Location"])
        (e,) = self.entries("2026-10")
        self.assertEqual((e["entry_date"], e["day_known"], e["amount_cents"], e["category"], e["bill_id"]),
                         ("2026-10-01", 0, -4250, "Fees", 1))
        self.assertIn('name="amount:1" value="42.50"', self.bills_section("2026-11"))  # the latest month's amount
        self.post("/log/bills", {"month": "2026-10", "bill": "1", "amount:1": "42.50"})
        self.assertEqual(len(self.entries("2026-10")), 1)  # logging twice doesn't add it twice

    def test_the_statement_amount_is_used_when_its_in(self):
        with Store(self.db) as st:
            st.add_bill("Fibernet", "Utilities", -6999, 13, "2026-09")
        oct_ = self.bills_section("2026-10")
        self.assertIn('value="70.99"', oct_)  # October's charge, not the $69.99 it was set up with
        self.assertIn("from the statement (2026-10-13); last $69.99", oct_)
        self.post("/log/bills", {"month": "2026-10", "bill": "1", "amount:1": "70.99"})
        (e,) = self.entries("2026-10")
        self.assertEqual((e["entry_date"], e["day_known"]), ("2026-10-13", 1))
        html = self.get("/log", month="2026-10")[1]
        self.assertIn('<span class="pill ok">matched</span>', html)

    def test_a_spreadsheet_row_counts_as_logged(self):
        with Store(self.db) as st:
            st.add_bill("Fibernet", "Utilities", -6999, None, "2026-09")
            st.add_bill("Fibernet", "Utilities", -20000, None, "2026-09")  # same vendor, another amount: still due
        (self.csv / "Oct 2026.csv").write_text("Date,Cost,Merchant,Category,Payment,Notes\nMonthly,70.99,Fibernet,Utilities,,\n")
        self.post("/sheet/sync")
        oct_ = self.bills_section("2026-10")
        self.assertIn("Logged: Fibernet (in your spreadsheet).", oct_)
        self.assertIn('name="bill" value="2"', oct_)
        self.assertNotIn('name="bill" value="1"', oct_)

    def test_stop_and_restart(self):
        with Store(self.db) as st:
            st.add_bill("Gym", "Fees", -4000, 1, "2026-09")
        self.post("/log/bills/1/stop", {"month": "2026-10"})
        self.assertIn('name="bill" value="1"', self.bills_section("2026-09"))  # earlier months: still due
        self.assertIn("Stopped: Gym.", self.bills_section("2026-11"))
        self.post("/log/bills/1/stop", {"month": "2026-11", "again": "1"})
        self.assertIn('name="bill" value="1"', self.bills_section("2026-11"))

    def test_suggested_from_statements(self):
        sec = self.bills_section("2026-10")
        self.assertIn("aren't bills yet", sec)
        vendor = sec.split('name="vendor" value="Fibernet')[1].split('"')[0]
        vendor = "Fibernet" + vendor
        self.post("/log/bills/add", {"month": "2026-10", "vendor": vendor, "category": "Utilities", "amount": "70.99",
                                     "day": "13"})
        with Store(self.db) as st:
            (bill,) = st.bills()
        self.assertEqual((bill["amount_cents"], bill["day"], bill["started"]), (-7099, 13, "2026-10"))
        self.assertNotIn('name="vendor" value="Fibernet', self.bills_section("2026-10"))  # no longer suggested
        r = self.post("/log/bills/add", {"month": "2026-10", "vendor": "Fibernet", "amount": "71.50"})
        self.assertIn("is+already+a+bill", r.headers["Location"])
        with Store(self.db) as st:
            self.assertEqual(len(st.bills()), 1)

    def test_not_a_bill(self):
        sec = self.bills_section("2026-10")
        merchant = sec.split('name="vendor" value="Fibernet')[1].split('name="merchant" value="')[1].split('"')[0]
        r = self.post("/log/bills/not-a-bill", {"month": "2026-10", "merchant": merchant, "vendor": "Fibernet",
                                                "amount": "70.99"})
        self.assertIn("no+longer+suggested", r.headers["Location"])
        sec = self.bills_section("2026-10")
        self.assertNotIn('name="vendor" value="Fibernet', sec)
        self.assertIn("Marked not bills: Fibernet ($70.99).", sec)
        self.post("/log/bills/not-a-bill", {"month": "2026-10", "merchant": merchant, "again": "1"})
        self.assertIn('name="vendor" value="Fibernet', self.bills_section("2026-10"))
        with Store(self.db) as st:
            self.assertIsNone(st.setting("not_bills"))

    def test_still_to_be_charged_and_hiding(self):
        with Store(self.db) as st:
            st.add_bill("Fibernet", "Utilities", -6999, 13, "2026-10")  # on October's statement
            st.add_bill("Gym", "Fees", -4000, None, "2026-10")  # not charged
            st.add_bill("Water", "Utilities", -2500, None, "2026-10")
            st.add_log_entry(date(2026, 10, 1), -2500, "Water", "Utilities", day_known=False, bill_id=3)  # logged, not charged
        sec = self.bills_section("2026-10")
        self.assertNotIn("not charged yet", sec)
        self.assertIn('Not logged yet</td><td class="num">$110.99</td>', sec)  # Fibernet $70.99 + Gym $40
        self.post("/log/bills/toggle", {"month": "2026-10", "hidden": "1"})
        sec = self.bills_section("2026-10")
        self.assertIn("Show bills", sec)
        self.assertNotIn('name="bill"', sec)
        self.assertIn("2 bills not logged yet:\n   <strong>$110.99</strong>.", sec)  # the summary stays
        self.post("/log/bills/toggle", {"month": "2026-10", "hidden": "0"})
        self.assertIn('name="bill"', self.bills_section("2026-10"))

    def test_tick_all_and_none(self):
        with Store(self.db) as st:
            st.add_bill("Gym", "Fees", -4000, None, "2026-10")
            st.add_bill("Water", "Utilities", -2500, None, "2026-10")
        html = self.post("/log/bills", {"month": "2026-10", "tick": "none", "amount:1": "41.00", "amount:2": "25.00"}
                         ).get_data(as_text=True)
        self.assertIn("Spending log <span class=\"muted-h\">October 2026", html)
        self.assertNotIn('name="bill" value="1" checked', html)
        self.assertNotIn('name="bill" value="2" checked', html)
        self.assertIn('name="amount:1" value="41.00"', html)  # what was typed is kept
        self.assertEqual(self.entries(), [])  # nothing logged
        html = self.post("/log/bills", {"month": "2026-10", "tick": "all", "bill": "1"}).get_data(as_text=True)
        self.assertIn('name="bill" value="1" checked', html)
        self.assertIn('name="bill" value="2" checked', html)

