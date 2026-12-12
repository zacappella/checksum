"""The reconciler (pure matching rules) and the Reconcile page. Synthetic data only."""
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

from checksum.config import ConfigError, load_reconcile_rules
from checksum.reconcile import BankRow, Rules, SheetRow, reconcile
from checksum.store import Store
from tests.test_web_store import Base

_n = iter(range(1, 10_000))


def S(day, cents, vendor, month=3, known=True, tab="Mar 2026"):
    n = next(_n)
    return SheetRow(f"{tab}|{n}", tab, 2026, month, n, date(2026, month, day if known else 1), known, cents, vendor)


def B(m, day, cents, desc, account=1, name="Checking"):
    n = next(_n)
    return BankRow(f"{account}|{n}", n, account, name, date(2026, m, day), cents, desc)


def run(sheet, bank, months=((2026, 3),), rules=None):
    return reconcile(sheet, bank, list(months), rules)


def kinds(r):
    return sorted(f.kind for f in r.findings)


class TestMatching(unittest.TestCase):
    def test_exact_match_within_the_window_and_sign(self):
        r = run([S(5, -1200, "Cafe"), S(5, 3000, "Payroll")],
                [B(3, 7, -1200, "CAFE 123"), B(3, 5, 3000, "PAYROLL"), B(3, 6, 1200, "REFUND CAFE")])
        self.assertEqual(len(r["2026-03"].matches), 2)
        self.assertEqual([f.bank[0].description for f in r["2026-03"].findings], ["REFUND CAFE"])  # sign matters

    def test_window_limits(self):
        r = run([S(10, -500, "A"), S(10, -600, "B")], [B(3, 7, -500, "A EARLY"), B(3, 17, -600, "B LATE")])
        self.assertEqual(kinds(r["2026-03"]), ["bank_only", "bank_only", "sheet_only", "sheet_only"])

    def test_closest_charge_wins_and_each_charge_is_used_once(self):
        sheet = [S(3, -423, "Amazon"), S(10, -423, "Amazon")]
        bank = [B(3, 11, -423, "AMAZON"), B(3, 4, -423, "AMAZON")]
        m = run(sheet, bank)["2026-03"].matches
        self.assertEqual({(x.sheet.entry_date.day, x.bank[0].posted.day) for x in m}, {(3, 4), (10, 11)})

    def test_monthly_rows_prefer_their_own_month_and_months_never_share_a_charge(self):
        sheet = [S(1, -21500, "Loan", month=9, known=False, tab="Sep"), S(1, -21500, "Loan", month=10, known=False, tab="Oct")]
        bank = [B(8, 29, -21500, "DEPT EDUCATION"), B(9, 29, -21500, "DEPT EDUCATION"), B(10, 29, -21500, "DEPT EDUCATION")]
        r = run(sheet, bank, months=((2026, 9), (2026, 10)))
        got = {k: [m.bank[0].posted for m in v.matches] for k, v in r.items()}
        self.assertEqual(got, {"2026-09": [date(2026, 9, 29)], "2026-10": [date(2026, 10, 29)]})

    def test_split_charge(self):
        r = run([S(12, -7500, "Garden Center")], [B(3, 12, -7410, "GARDEN CENTER 12", 2, "Card"), B(3, 12, -90, "GARDEN CENTER 12", 2, "Card"),
                                           B(3, 12, -90, "OTHER SHOP", 2, "Card")])
        m = r["2026-03"].matches
        self.assertEqual((m[0].kind, sorted(b.amount_cents for b in m[0].bank)), ("split", [-7410, -90]))
        self.assertEqual([f.bank[0].description for f in r["2026-03"].findings], ["OTHER SHOP"])

    def test_amount_differs_needs_the_vendor_and_a_small_difference(self):
        r = run([S(1, -6999, "Fibernet", known=False), S(20, -4800, "Noodle Bar"), S(20, -1000, "Shoes")],
                [B(3, 13, -7099, "ACH FIBERNET-INTERNET"), B(3, 21, -6120, "TST*NOODLE BAR"), B(3, 20, -1100, "GROCER")])
        f = {x.kind: x for x in r["2026-03"].findings if x.kind == "amount_differs"}
        diffs = sorted(x.sheet.vendor for x in r["2026-03"].findings if x.kind == "amount_differs")
        self.assertEqual(diffs, ["Fibernet", "Noodle Bar"])  # a 27.5% tip still counts
        self.assertIn("sheet_only", kinds(r["2026-03"]))  # Shoes vs GROCER: no shared vendor word
        self.assertTrue(f)

    def test_transfers_reversals_and_rules_are_set_aside(self):
        bank = [B(3, 2, -140250, "APPLECARD GSBANK PAYMENT", 1, "Checking"), B(3, 2, 140250, "ACH Deposit Internet transfer", 2, "Card"),
                B(3, 28, -24100, "VC* ANIMAL HOSPITAL", 2, "Card"), B(3, 28, 24100, "VC* ANIMAL HOSPITAL", 2, "Card"),
                B(3, 31, 8, "Dividend Deposit"), B(3, 13, -9900, "CHASE CREDIT CRD EPAY"), B(3, 15, -2500, "LUNCH SPOT")]
        r = run([], bank)["2026-03"]
        reasons = sorted(why.split(" ")[0] for _, why in r.set_aside)
        self.assertEqual(reasons, ["ignored", "reversed", "reversed", "transfer", "transfer", "transfer"])
        self.assertEqual([f.bank[0].description for f in r.findings], ["LUNCH SPOT"])

    def test_a_sheet_row_that_records_a_transfer_still_matches_it(self):
        bank = [B(3, 5, 80000, "Deposit Transfer from Share 0007", 1, "Checking"), B(3, 5, -80000, "Withdrawal Transfer to Share 0004", 3, "Savings")]
        r = run([S(5, 80000, "Maple CU")], bank)["2026-03"]
        self.assertEqual(len(r.matches), 1)
        self.assertEqual(r.matches[0].bank[0].account, "Checking")
        self.assertEqual(r.findings, [])
        self.assertEqual(len(r.set_aside), 1)  # the other leg

    def test_only_synced_months_report_bank_findings(self):
        r = run([S(5, -100, "X")], [B(3, 5, -100, "X"), B(4, 9, -999, "APRIL THING")])
        self.assertEqual(list(r), ["2026-03"])
        self.assertEqual(r["2026-03"].findings, [])

    def test_fingerprints_are_stable(self):
        sheet, bank = [S(5, -100, "Cafe")], [B(3, 9, -999, "Elsewhere")]
        a = [f.fingerprint for f in run(sheet, bank)["2026-03"].findings]
        b = [f.fingerprint for f in run(list(sheet), list(bank))["2026-03"].findings]
        self.assertEqual(a, b)
        self.assertEqual(len(set(a)), 2)

    def test_custom_rules(self):
        bank = [B(3, 5, -50000, "PAYPAL TRANSFER"), B(3, 31, 8, "Dividend Deposit")]
        r = run([], bank, rules=Rules(transfer_patterns=(r"paypal transfer",), ignore_patterns=()))["2026-03"]
        self.assertEqual([f.bank[0].description for f in r.findings], ["Dividend Deposit"])


class TestRulesConfig(unittest.TestCase):
    def test_defaults_and_validation(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.toml"
            self.assertEqual(load_reconcile_rules(p).ignore_patterns, ("^dividend deposit\\b",))  # no file: defaults
            p.write_text('[reconcile]\ntransfer_patterns = ["paypal transfer"]\n')
            self.assertEqual(load_reconcile_rules(p).transfer_patterns, ("paypal transfer",))
            for bad in ('[reconcile]\ntransfer_patterns = ["("]\n', '[reconcile]\nignore = []\n', '[reconcile]\nignore_patterns = "x"\n'):
                p.write_text(bad)
                with self.assertRaises(ConfigError):
                    load_reconcile_rules(p)


MARCH = "Date,Cost,Merchant,Category,Payment,Notes\n5,150.25,Grocery,Food,,\n6,12.00,Nowhere Cafe,Food,,\n9,41.00,Fuel,Gas,,\n2,-,Payroll,Salary,2000.00,\n"


class TestReconcilePage(Base):
    def setUp(self):
        super().setUp()
        from checksum.bulk import import_folder
        from tests.fixtures import credit_union_pages, render_pages
        pdfs = Path(self.tmp) / "pdfs"
        pdfs.mkdir()
        render_pages(credit_union_pages(), str(pdfs / "cu.pdf"))
        with Store(self.db) as st:
            import_folder(st, pdfs, create_owner="me")
        (self.csv / "Mar 2026.csv").write_text(MARCH)
        self.post("/sheet/sync")

    def page(self, **q):
        r = self.client.get("/reconcile", query_string=q)
        return r.status_code, r.get_data(as_text=True)

    def fp_of(self, html, text):
        import re
        return re.search(re.escape(text) + r'.*?name="fp" value="([0-9a-f]+)"', html, re.S).group(1)

    def test_page_shows_unlogged_charges_and_the_rest_for_reference(self):
        code, html = self.page()
        self.assertEqual(code, 200)
        self.assertIn("<h1>Anomalies 2026-03</h1>", html)
        self.assertIn('href="/anomalies" aria-current="page">Anomalies', html)
        unlogged = html.split('<h2 id="unlogged">')[1].split("<h2>For reference</h2>")[0]
        self.assertIn("HARDWARE STORE", unlogged)  # the only charge never logged
        self.assertNotIn("Nowhere Cafe", unlogged)
        self.assertNotIn("FUEL STATION", unlogged)
        self.assertIn("Add checked to log (1)", html)
        self.assertIn("Logged at a different amount (1): you logged\n    $1.00 more than was charged", html)  # 41.00 vs 40.00
        self.assertIn("Logged, no charge in any statement (1)", html)  # Nowhere Cafe
        self.assertIn("Logged and charged (2)", html)  # grocery + payroll
        self.assertIn("Dividend Deposit", html)  # set aside
        self.assertNotIn("Needs fixing", html)
        self.assertEqual(self.client.get("/anomalies").status_code, 200)

    def test_flag_leave_out_undo_and_overview(self):
        _, html = self.page()
        fp = self.fp_of(html, "HARDWARE STORE")
        self.assertIn("2026-03: 1 charge in your statements you didn&#39;t log.", self.client.get("/").get_data(as_text=True))
        r = self.post("/reconcile/decide", {"fingerprint": fp, "month": "2026-03", "decision": "confirmed", "note": "not me"})
        self.assertEqual(r.status_code, 302)
        _, html = self.page()
        self.assertIn("Flagged to look into", html)
        self.assertIn("not me", html)
        self.assertIn("None: every charge in 2026-03", html)
        self.assertNotIn("2026-03: 1 charge", self.client.get("/").get_data(as_text=True))
        self.post("/reconcile/decide", {"fingerprint": fp, "month": "2026-03", "decision": "reopen"})
        self.post("/reconcile/decide", {"fingerprint": fp, "month": "2026-03", "decision": "dismissed"})
        _, html = self.page()
        self.assertIn("Left out of the log (1)", html)
        self.assertNotIn("Flagged to look into", html)
        self.post("/reconcile/decide", {"fingerprint": fp, "month": "2026-03", "decision": "reopen"})
        self.assertIn("Add checked to log (1)", self.page()[1])

    def test_bad_requests(self):
        self.assertEqual(self.page(month="2025-01")[0], 404)
        r = self.post("/reconcile/decide", {"fingerprint": "0" * 24, "month": "2026-03", "decision": "dismissed"})
        self.assertEqual(r.status_code, 400)
        fp = self.fp_of(self.page()[1], "HARDWARE STORE")
        self.assertEqual(self.post("/reconcile/decide", {"fingerprint": fp, "month": "2026-03", "decision": "maybe"}).status_code, 400)
        self.assertEqual(self.post("/reconcile/decide", {"fingerprint": fp, "month": "2026-03", "decision": "dismissed"},
                                   csrf="bad").status_code, 403)
        self.assertEqual(self.client.post("/reconcile/fix").status_code in (403, 404, 405), True)  # the amount fixes are gone

    def test_empty_state(self):
        from checksum.web import create_app
        from tests.test_web import TOKEN
        app = create_app(TOKEN, db_path=Path(self.tmp) / "empty.db", config_loader=lambda: self.cfg)
        c = app.test_client()
        self.login(c)
        self.assertIn("Nothing to check yet", c.get("/anomalies").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()


class TestInProgressMonths(unittest.TestCase):
    def test_rows_after_statement_coverage_wait_instead_of_becoming_findings(self):
        sheet = [S(28, -1000, "Late October", month=10, tab="Oct"),         # covered, unmatched: a real finding
                 S(3, -2000, "Cafe", month=11, tab="Nov"),                    # after coverage: waiting
                 S(1, -5000, "Rent", month=11, known=False, tab="Nov")]       # Monthly in Nov: waiting
        r = reconcile(sheet, [], [(2026, 10), (2026, 11)], covered_until=date(2026, 10, 31))
        self.assertFalse(r["2026-10"].in_progress)
        self.assertEqual([f.sheet.vendor for f in r["2026-10"].findings], ["Late October"])
        nov = r["2026-11"]
        self.assertTrue(nov.in_progress)
        self.assertEqual(nov.findings, [])
        self.assertEqual([s.vendor for s in nov.waiting], ["Rent", "Cafe"])

    def test_a_statement_ending_mid_month_still_checks_the_covered_days(self):
        sheet = [S(10, -1000, "Early", month=11, tab="Nov"), S(25, -2000, "Late", month=11, tab="Nov")]
        nov = reconcile(sheet, [], [(2026, 11)], covered_until=date(2026, 11, 16))["2026-11"]
        self.assertTrue(nov.in_progress)
        self.assertEqual([f.sheet.vendor for f in nov.findings], ["Early"])
        self.assertEqual([s.vendor for s in nov.waiting], ["Late"])

    def test_without_coverage_nothing_waits(self):
        r = reconcile([S(3, -2000, "Cafe", month=11, tab="Nov")], [], [(2026, 11)], covered_until=None)
        self.assertEqual((len(r["2026-11"].findings), r["2026-11"].waiting, r["2026-11"].in_progress), (1, [], False))


class TestInProgressPages(Base):
    """The synthetic credit union's statements end 2026-03-31; a spending-log tab for April is in progress."""

    page = TestReconcilePage.page

    def setUp(self):
        super().setUp()
        from checksum.bulk import import_folder
        from tests.fixtures import credit_union_pages, render_pages
        pdfs = Path(self.tmp) / "pdfs"
        pdfs.mkdir()
        render_pages(credit_union_pages(), str(pdfs / "cu.pdf"))
        with Store(self.db) as st:
            import_folder(st, pdfs, create_owner="me")
        (self.csv / "Mar 2026.csv").write_text(MARCH)
        (self.csv / "Apr 2026.csv").write_text("Date,Cost,Merchant,Category,Payment,Notes\n"
                                              "Monthly,1200.00,Landlord,Housing,,\n3,55.00,Grocer,Groceries,,\n"
                                              "5,-,Shop,Refund,20.00,\n9,-,Employer,Salary,2000.00,\n")
        self.post("/sheet/sync")

    def test_reconcile_waits_and_overview_stays_quiet(self):
        code, html = self.page(month="2026-04")
        self.assertEqual(code, 200)
        self.assertIn("2026-04 isn't over in your statements yet.", html)
        self.assertIn("They run to 2026-03-31", html)
        self.assertIn("Not covered by statements yet (4)", html)
        self.assertIn("None so far.", html)
        home = self.client.get("/").get_data(as_text=True)
        self.assertNotIn("2026-04:", home)
        self.assertIn("2026-03: 1 charge in your statements", home)  # March is still checked as before

    def test_cash_flow_and_trends_use_the_spending_log(self):
        html = self.client.get("/cashflow").get_data(as_text=True)
        self.assertIn("Cash flow <span class=\"muted-h\">April 2026</span>", html)
        self.assertIn("<strong>In progress.</strong> No statements cover April 2026 yet", html)
        self.assertIn("Apr (log)", html)
        self.assertIn("<strong>$2,000.00</strong><span>money in</span>", html)
        self.assertIn("<strong>$1,235.00</strong><span>spending</span>", html)  # 1200 + 55 - 20 refund
        self.assertIn("Largest entries in your spending log for April 2026", html)
        year = self.client.get("/cashflow?view=year").get_data(as_text=True)  # a year with a month in progress
        self.assertIn("Includes April 2026 from your spending log.", year)
        self.assertIn("Landlord", html)
        self.assertNotIn("Partial month.", html)
        trends = self.client.get("/trends").get_data(as_text=True)
        self.assertIn("Apr: from your log", trends)
        self.assertIn("has no statements yet: its amounts come", trends)
