import unittest
from datetime import date

from checksum import sheetparse as sp

HEADER = ["Day", "Amount", "Category", "Vendor", "Notes"]


def tab(rows, **kw):
    return sp.parse_tab(rows, 2026, 1, **kw)


class TestTabNames(unittest.TestCase):
    def test_recognized_forms(self):
        for name in ("Jan 2026", "January 2026", "jan-2026", "2026-01", "2026/1", "01/2026", "1-2026", "Jan '26",
                     "Jan ’26", "JANUARY 2026", "2026 Jan", "January, 2026"):
            self.assertEqual(sp.parse_tab_name(name), (2026, 1), name)
        self.assertEqual(sp.parse_tab_name("Sept 2026"), (2026, 9))
        self.assertEqual(sp.parse_tab_name("Dec 2025"), (2025, 12))

    def test_not_month_tabs(self):
        for name in ("Summary", "Template", "Budget 2026", "2026", "13/2026", "2026-13", "", "Sheet1", "Mayor 2026"):
            self.assertIsNone(sp.parse_tab_name(name), name)

    def test_year_less_names_need_a_default(self):
        self.assertIsNone(sp.parse_tab_name("March"))
        self.assertEqual(sp.parse_tab_name("March", default_year=2026), (2026, 3))


class TestAmounts(unittest.TestCase):
    def test_valid(self):
        for text, cents in [("12", 1200), ("12.5", 1250), ("$1,234.50", 123450), ("(12.00)", -1200), ("-12", -1200),
                            ("12-", -1200), ("−12.00", -1200), (" $ 3.99 ", 399), (".5", 50), ("0", 0),
                            ("-$5.00", -500), ("1234567.89", 123456789)]:
            self.assertEqual(sp.parse_amount(text), cents, text)

    def test_invalid(self):
        for text in ("", "   ", "abc", "12.345", "1,23", "12.3.4", "$", "--", "12 USD", "1,2345.00", "twelve"):
            with self.assertRaises(ValueError, msg=text):
                sp.parse_amount(text)


class TestDates(unittest.TestCase):
    def test_day_only_uses_tab_month(self):
        self.assertEqual(sp.parse_entry_date("5", 2026, 1), date(2026, 1, 5))
        self.assertEqual(sp.parse_entry_date("05", 2026, 2), date(2026, 2, 5))

    def test_nonexistent_day(self):
        with self.assertRaises(ValueError):
            sp.parse_entry_date("30", 2026, 2)

    def test_full_and_partial_dates(self):
        for text in ("2026-01-05", "1/5/2026", "1/5/26", "Jan 5, 2026", "January 5 2026", "5-Jan-2026", "1/5", "Jan 5", "5 Jan"):
            self.assertEqual(sp.parse_entry_date(text, 2026, 1), date(2026, 1, 5), text)

    def test_year_boundary_picks_nearest_year(self):
        self.assertEqual(sp.parse_entry_date("12/31", 2026, 1), date(2025, 12, 31))
        self.assertEqual(sp.parse_entry_date("1/2", 2025, 12), date(2026, 1, 2))
        self.assertEqual(sp.parse_entry_date("6/15", 2026, 6), date(2026, 6, 15))

    def test_leap_day(self):
        self.assertEqual(sp.parse_entry_date("2/29", 2028, 2), date(2028, 2, 29))
        with self.assertRaises(ValueError):
            sp.parse_entry_date("2/29", 2026, 2)

    def test_garbage(self):
        for text in ("", "soon", "13/45", "0"):
            with self.assertRaises(ValueError, msg=text):
                sp.parse_entry_date(text, 2026, 1)


class TestColumns(unittest.TestCase):
    def test_aliases_case_and_order_independent(self):
        c = sp.find_columns([["Notes", "MERCHANT:", " cost ", "date"]])
        self.assertEqual(c.index, {"date": 3, "amount": 2, "vendor": 1, "notes": 0})

    def test_header_below_title_rows(self):
        c = sp.find_columns([["My spending", "", ""], [], ["Date", "Amount", "Vendor"]])
        self.assertEqual(c.header_row, 3)

    def test_overrides(self):
        c = sp.find_columns([["When", "Paid", "Shop"]], {"date": "when", "amount": "paid", "vendor": "shop"})
        self.assertEqual(c.index, {"date": 0, "amount": 1, "vendor": 2})

    def test_missing_required_column_is_a_tab_error(self):
        with self.assertRaises(sp.TabError) as cm:
            sp.find_columns([["Date", "Amount"]])
        self.assertIn("vendor", str(cm.exception))

    def test_duplicate_and_shared_columns_warn(self):
        c = sp.find_columns([["Date", "Amount", "Cost", "Vendor"]])
        self.assertTrue(any("first" in w for w in c.warnings))


class TestParseTab(unittest.TestCase):
    def test_basic_rows_with_spending_positive(self):
        r = tab([HEADER, ["5", "12.50", "Food", "Joe's Deli", "lunch"], ["6", "(3.00)", "Food", "Refund Co", ""]])
        self.assertEqual([(e.entry_date, e.amount_cents, e.vendor, e.category, e.notes) for e in r.entries],
                         [(date(2026, 1, 5), -1250, "Joe's Deli", "Food", "lunch"),
                          (date(2026, 1, 6), 300, "Refund Co", "Food", None)])
        self.assertEqual((r.rows_read, r.problems), (2, []))
        self.assertEqual([e.row_number for e in r.entries], [2, 3])

    def test_spending_negative_sheets_are_kept_as_written(self):
        r = tab([HEADER, ["5", "-12.50", "Food", "X", ""], ["6", "2000", "Income", "Employer", ""]], spending_sign="negative")
        self.assertEqual([e.amount_cents for e in r.entries], [-1250, 200000])

    def test_income_category_flips_in_spending_positive_sheets(self):
        r = tab([HEADER, ["5", "2000", "Paycheck", "Employer", ""], ["6", "10", "Food", "X", ""]],
                income_categories=("income", "PAYCHECK"))
        self.assertEqual([e.amount_cents for e in r.entries], [200000, -1000])

    def test_bad_rows_become_errors_and_do_not_stop_parsing(self):
        r = tab([HEADER, ["x", "5", "", "V", ""], ["5", "abc", "", "V", ""], ["", "5", "", "V", ""], ["6", "", "", "V", ""],
                 ["7", "1.00", "", "OK", ""]])
        self.assertEqual([e.vendor for e in r.entries], ["OK"])
        errs = [p for p in r.problems if p.severity == "error"]
        self.assertEqual([p.row_number for p in errs], [2, 3, 4, 5])
        self.assertIn("not a recognizable date", errs[0].message)
        self.assertIn("is not a valid dollar amount", errs[1].message)
        self.assertEqual(errs[0].raw[0], "x")  # the original row travels with the problem

    def test_blank_rows_totals_and_short_rows(self):
        r = tab([["Title"], HEADER, [], ["", "", "", "", ""], ["5", "1.00"], ["", "99.00", "", "Total", ""], ["Total", "99"]])
        self.assertEqual(len(r.entries), 1)  # the short row: missing cells read as empty
        self.assertEqual([p.severity for p in r.problems], ["warning"])
        self.assertIn("No vendor", r.problems[0].message)
        self.assertEqual(r.entries[0].vendor, "(no vendor)")
        self.assertEqual(r.ignored_rows, 2)

    def test_total_label_is_exact_so_real_vendors_survive(self):
        r = tab([HEADER, ["5", "20.00", "Alcohol", "Total Wine", ""], ["Subtotal:", "20"], ["Grand Total", "20"],
                 ["", "20", "", "Sum", ""]])
        self.assertEqual([e.vendor for e in r.entries], ["Total Wine"])
        self.assertEqual((r.problems, r.ignored_rows), ([], 3))

    def test_note_only_row_warns(self):
        r = tab([HEADER, ["", "", "Food", "", "stray note"]])
        self.assertEqual((len(r.entries), r.problems[0].severity), (0, "warning"))

    def test_date_outside_tab_month_warns_but_is_kept(self):
        r = tab([HEADER, ["2/3", "1.00", "", "V", ""]])
        self.assertEqual(r.entries[0].entry_date, date(2026, 2, 3))
        self.assertIn("outside this tab's month", r.problems[0].message)

    def test_duplicate_rows_flagged_and_hashes_stay_distinct(self):
        r = tab([HEADER, ["5", "4.50", "Food", "Coffee", ""], ["5", "4.50", "Food", "coffee ", ""], ["6", "4.50", "Food", "Coffee", ""]])
        self.assertEqual(len({e.row_hash for e in r.entries}), 3)
        dup = [p for p in r.problems if "duplicate" in p.message]
        self.assertEqual([p.row_number for p in dup], [3])
        self.assertIn("row 2", dup[0].message)

    def test_hash_ignores_row_position_and_notes(self):
        a = tab([HEADER, ["5", "4.50", "Food", "Coffee", "one"]]).entries[0]
        b = tab([HEADER, [], [], ["5", "4.50", "Other", "COFFEE", "two"]]).entries[0]
        self.assertEqual(a.row_hash, b.row_hash)

    def test_zero_amount_warns(self):
        r = tab([HEADER, ["5", "0", "", "V", ""]])
        self.assertEqual((len(r.entries), r.problems[0].message), (1, "Amount is zero."))

    def test_no_header_is_one_tab_level_error(self):
        r = tab([["a", "b"], ["1", "2"]])
        self.assertEqual((r.entries, [(p.row_number, p.severity) for p in r.problems]), ([], [(0, "error")]))

    def test_empty_tab(self):
        self.assertEqual(tab([]).problems[0].severity, "error")

    def test_bad_sign_option(self):
        with self.assertRaises(ValueError):
            tab([HEADER], spending_sign="sideways")


if __name__ == "__main__":
    unittest.main()


class TestCostAndPaymentLayout(unittest.TestCase):
    """A budget tab with fixed "Monthly" bills on top, spending in Cost, money in under Payment (Cost shows "-"),
    and summary rows at the bottom. Synthetic values."""
    HEADER = ["Date", "Cost", "Merchant", "Category", "Payment", "Notes"]

    def rows(self):
        return [self.HEADER,
                ["Monthly", "100.00", "Example Loan Co", "Loan", "", ""],
                ["Monthly", "15.99", "Streaming Co", "Subscription", "", ""],
                ["3", "42.10", "Grocer", "Groceries", "", ""],
                ["7", "-", "Employer", "Salary", "2,000.00", ""],
                ["9", "-", "Shop", "Refund", "25.5", "returned shoes"],
                ["", "", "", "", "", ""],
                ["Total Spent:", "158.09", "", "", "", ""],
                ["Total Earned:", "2025.50", "", "", "", ""],
                ["Delta", "1867.41", "", "A free-text comment about the month", "", ""],
                ["NOTES", "Ended up pulling $500 from savings", "", "", "", ""]]

    def test_every_row_is_read(self):
        t = sp.parse_tab(self.rows(), 2026, 10)
        self.assertEqual(t.problems, [])
        self.assertEqual([(e.entry_date.day, e.amount_cents, e.day_known) for e in t.entries],
                         [(1, -10000, False), (1, -1599, False), (3, -4210, True), (7, 200000, True), (9, 2550, True)])
        self.assertEqual(t.ignored_rows, 4)  # the three summary rows and the notes row

    def test_income_is_money_in_whatever_the_spending_sign(self):
        t = sp.parse_tab(self.rows(), 2026, 10, spending_sign="negative")
        self.assertEqual([e.amount_cents for e in t.entries if e.vendor == "Employer"], [200000])

    def test_both_amounts_on_one_row_is_an_error(self):
        rows = [self.HEADER, ["7", "10.00", "Employer", "Salary", "2,000.00", ""]]
        t = sp.parse_tab(rows, 2026, 10)
        self.assertEqual(t.entries, [])
        self.assertIn("both a 'Cost' and a 'Payment' amount", t.problems[0].message)

    def test_payment_method_column_is_not_income(self):
        rows = [["Date", "Amount", "Vendor", "Payment"], ["3", "12.00", "Cafe", "Visa"]]
        t = sp.parse_tab(rows, 2026, 10)
        self.assertEqual([e.amount_cents for e in t.entries], [-1200])

    def test_google_csv_download_names(self):
        self.assertEqual(sp.parse_tab_name("October - Budget", 2026), (2026, 10))
        self.assertEqual(sp.parse_tab_name("Household 2026 - Sep 2026"), (2026, 9))
        self.assertIsNone(sp.parse_tab_name("October - Budget"))  # no year anywhere and no default
        self.assertIsNone(sp.parse_tab_name("Budget - Notes", 2026))
