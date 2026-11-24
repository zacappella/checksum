"""One PDF holding several statements: page claiming, account segments, and the parser features real layouts
needed (period from closing date + cycle length, year-less period start, undated transaction lines)."""
import contextlib
import io
import os
import re
import tempfile
import unittest
from dataclasses import replace
from datetime import date
from unittest import mock

from checksum import parse_pdf, parse_pdf_all, validate
from checksum.cli import main as cli_main
from checksum.generic import Section, StatementConfig, find_period, parse_lines
from checksum.institutions import ALL_CONFIGS
from tests.example_institutions import example_credit_union as cu
from checksum.models import AccountKind, ParseError
from checksum.registry import detect_configs, parse_all
from tests.fixtures import credit_union_pages, render_pages


def lines_of(pages):
    return [(p, n, t) for p, page in enumerate(pages, 1) for n, t in enumerate(page, 1)]


class TestSplitting(unittest.TestCase):
    def test_one_pdf_becomes_one_statement_per_account(self):
        stmts = parse_all(lines_of(credit_union_pages()), [cu.CARD, cu.SHARES])
        self.assertEqual([(s.institution, s.account_label, s.account_key) for s in stmts], [
            ("Example FCU Visa", "", ""), ("Example FCU", "REGULAR SHARE", "0001"),
            ("Example FCU", "CHECKING", "0004"), ("Example FCU", "SAVINGS", "0007")])
        for s in stmts:
            self.assertTrue(validate(s).ok, (s.account_label, validate(s).problems))
        card, regular, checking, savings = stmts
        self.assertEqual(card.kind, AccountKind.CARD)
        self.assertEqual((card.period_start, card.period_end), (date(2026, 3, 1), date(2026, 3, 31)))
        self.assertEqual([t.amount_cents for t in card.transactions], [-4050, 1000])
        self.assertEqual((checking.opening_cents, checking.closing_cents), (100000, 280975))
        self.assertEqual([t.amount_cents for t in checking.transactions], [200000, -15025, -4000])  # across a page break
        self.assertEqual(checking.transactions[0].description, "ACH Deposit EXAMPLE PAYROLL TYPE: PAYROLL")
        self.assertEqual(savings.period_start, date(2026, 3, 1))  # period comes from the shared preamble

    def test_a_bad_account_is_rejected_on_its_own(self):
        stmts = parse_all(lines_of(credit_union_pages(checking_closing="2,809.76")), [cu.CARD, cu.SHARES])
        self.assertEqual([validate(s).ok for s in stmts], [True, True, False, True])

    def test_configs_reading_the_same_page_are_ambiguous(self):
        both = replace(cu.SHARES, pages=None)  # claims every page, including the card's
        with self.assertRaisesRegex(ParseError, "ambiguous"):
            detect_configs(lines_of(credit_union_pages()), [cu.CARD, both])

    def test_unread_transaction_pages_fail_instead_of_dropping_accounts(self):
        pages = credit_union_pages(share_pages_marker="Page No.")  # the share config no longer recognizes its pages
        with self.assertRaisesRegex(ParseError, r"page\(s\) 4, 5 look like they list transactions"):
            parse_all(lines_of(pages), [cu.CARD, cu.SHARES])

    def test_configs_list_is_registered(self):
        self.assertIn(cu.CARD, ALL_CONFIGS)
        self.assertIn(cu.SHARES, ALL_CONFIGS)

    def test_pdf_roundtrip_and_single_statement_api(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "cu.pdf")
            render_pages(credit_union_pages(), path)
            self.assertEqual(len(parse_pdf_all(path)), 4)
            with self.assertRaisesRegex(ParseError, "holds 4 account statements"):
                parse_pdf(path)


def cfg(**kw):
    base = dict(institution="T", kind=AccountKind.CARD, detect=re.compile("T"), period=re.compile("(?!)"),
                opening=re.compile(r"Previous (?P<amt>\S+)"), closing=re.compile(r"New (?P<amt>\S+)"))
    return StatementConfig(**{**base, **kw})


class TestParserFeatures(unittest.TestCase):
    def test_period_from_closing_date_and_cycle_length(self):
        c = cfg(period=re.compile(r"Closing (?P<end>\S+)[\s\S]*?Days (?P<days>\d+)"))
        self.assertEqual(find_period("Closing 03/31/26\nDays 31", c), (date(2026, 3, 1), date(2026, 3, 31)))
        self.assertEqual(find_period("Closing 01/14/27\nDays 30", c), (date(2026, 12, 16), date(2027, 1, 14)))

    def test_period_start_without_a_year(self):
        c = cfg(period=re.compile(r"(?P<start>[A-Z][a-z]+ \d+) — (?P<end>[A-Z][a-z]+ \d+, \d{4})"))
        self.assertEqual(find_period("Jun 1 — Jun 30, 2026", c), (date(2026, 6, 1), date(2026, 6, 30)))
        self.assertEqual(find_period("Dec 15 — Jan 14, 2027", c), (date(2026, 12, 15), date(2027, 1, 14)))

    def test_undated_line_takes_the_previous_date(self):
        c = cfg(period=re.compile(r"Period (?P<start>\S+) to (?P<end>\S+)"), invert_printed=True,
                undated=re.compile(r"Cashback Adjustment "))
        text = ["Period 06/01/2026 to 06/30/2026", "Previous $100.00", "New $54.33",
                "06/10/2026 STORE RETURN -$46.60", "(RETURN)", "Cashback Adjustment -2% $0.93"]
        s = parse_lines([(1, i, t) for i, t in enumerate(text, 1)], c)
        self.assertEqual([(t.posted.day, t.amount_cents) for t in s.transactions], [(10, 4660), (10, -93)])
        self.assertTrue(validate(s).ok, validate(s).problems)

    def test_installments_count_in_their_month_and_interest_at_the_end(self):
        c = cfg(period=re.compile(r"Period (?P<start>\S+) to (?P<end>\S+)"), invert_printed=True,
                sections=[Section(re.compile(r"Transactions$"), None),
                          Section(re.compile(r"Installments$"), None, in_period_only=True),
                          Section(re.compile(r"Interest$"), None, active=False)],
                dated_at_end=re.compile(r"Interest charge \$"),
                skip=re.compile(r"^(?:This month|Total)"))
        text = ["Period 01/01/2026 to 01/31/2026", "Previous $100.00", "New $1,320.45",
                "Transactions", "01/05/2026 CORNER CAFE $20.00",
                "Installments", "03/02/2025 GADGET SHOP $299.00", "ORDER #A1", "This month’s installment: $24.91",
                "01/16/2026 LAPTOP DEPOT $1,190.00", "ORDER #B2", "Total financed $1,489.00",
                "Interest", "Interest charge $10.45", "Interest charge $0.00", "Total interest $10.45"]
        s = parse_lines([(1, i, t) for i, t in enumerate(text, 1)], c)
        self.assertEqual([(t.posted, t.amount_cents, t.description) for t in s.transactions],
                         [(date(2026, 1, 5), -2000, "CORNER CAFE"), (date(2026, 1, 16), -119000, "LAPTOP DEPOT ORDER #B2"),
                          (date(2026, 1, 31), -1045, "Interest charge")])
        self.assertTrue(validate(s).ok, validate(s).problems)

    def test_amount_before_description_and_trimmed_side_column(self):
        c = cfg(period=re.compile(r"Period (?P<start>\S+) to (?P<end>\S+)"), amount_index=0, kind=AccountKind.BANK,
                description_after_amount=True,
                sections=[Section(re.compile(r"Deposits"), +1), Section(re.compile(r"Withdrawals"), -1)],
                trim=re.compile(r"\s*There were \d+ .*$"))
        text = ["Period 03/01/2026 to 03/31/2026", "Previous $50.00", "New $1,037.34",
                "Deposits There were 1 deposit", "03/02 1,000.00 Direct Deposit Payroll Acme",
                "Withdrawals", "03/05 .32 Debit Card Purchase Gumball There were 2 other", "Machine",
                "03/09 12.34 Kiosk Coffee 99.99 Refill"]
        s = parse_lines([(1, i, t) for i, t in enumerate(text, 1)], c)
        self.assertEqual([(t.posted.day, t.amount_cents, t.description) for t in s.transactions],
                         [(2, 100000, "Direct Deposit Payroll Acme"), (5, -32, "Debit Card Purchase Gumball Machine"),
                          (9, -1234, "Kiosk Coffee 99.99 Refill")])
        self.assertTrue(validate(s).ok, validate(s).problems)


class CliBase(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        env = mock.patch.dict(os.environ, {"CHECKSUM_HOME": os.path.join(t.name, "home")})
        env.start()
        self.addCleanup(env.stop)
        self.pdf = os.path.join(t.name, "cu.pdf")
        render_pages(credit_union_pages(), self.pdf)

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli_main(list(args))
        return code, out.getvalue(), err.getvalue()


class TestCli(CliBase):
    def test_parse_reports_each_account(self):
        code, out, _ = self.cli("parse", self.pdf)
        self.assertEqual(code, 0)
        self.assertIn("== Example FCU: CHECKING (ID 0004)", out)
        self.assertIn("4 of 4 account statements tie out.", out)

    def test_import_by_key_and_by_last4(self):
        self.cli("accounts", "add", "Checking", "--institution", "Example FCU", "--kind", "bank", "--owner", "me")
        self.cli("accounts", "add", "Savings", "--institution", "Example FCU", "--kind", "bank", "--owner", "me",
                 "--last4", "0007")
        code, out, err = self.cli("import", self.pdf, "--account", "0004=Checking")
        self.assertEqual(code, 0, err)
        self.assertIn("Imported 3 new transaction(s) from Example FCU: CHECKING (ID 0004) into 'Checking'", out)
        self.assertIn("from Example FCU: SAVINGS (ID 0007) into 'Savings'", out)  # matched on last4
        self.assertIn("SKIPPED: Example FCU: REGULAR SHARE (ID 0001)", out)
        self.assertIn("SKIPPED: Example FCU Visa", out)

    def test_import_needs_keys_for_a_multi_statement_pdf(self):
        self.cli("accounts", "add", "Checking", "--institution", "X", "--kind", "bank", "--owner", "me")
        code, _, err = self.cli("import", self.pdf, "--account", "Checking")
        self.assertEqual(code, 2)
        self.assertIn("use KEY=ACCOUNT", err)
        code, _, err = self.cli("import", self.pdf)
        self.assertEqual(code, 2)
        self.assertIn("0004  Example FCU: CHECKING (ID 0004)", err)


if __name__ == "__main__":
    unittest.main()
