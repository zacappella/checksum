import os
import tempfile
import unittest
from datetime import date

from checksum import parse_pdf, validate
from checksum.dedupe import row_hashes
from checksum.models import NoParserError
from checksum.money import parse_money, MONEY_RE
from tests.fixtures import card_lines, checking_lines, render


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def pdf(self, lines):
        path = os.path.join(self.tmp.name, "s.pdf")
        render(lines, path)
        return path


class TestMoney(unittest.TestCase):
    def test_formats(self):
        for tok, cents in [("$1,234.56", 123456), ("(12.34)", -1234), ("-12.34", -1234),
                           ("12.34-", -1234), ("0.42", 42), ("-$5.00", -500), (".32", 32), ("$.08", 8)]:
            self.assertEqual(parse_money(tok), cents, tok)

    def test_rejects_garbage(self):
        with self.assertRaises(ValueError):
            parse_money("12,3.4")

    def test_token_finder_ignores_dates_and_ids(self):
        self.assertEqual([m.group() for m in MONEY_RE.finditer("01/05 STORE #123 REF 99887 84.17")], ["84.17"])
        self.assertEqual([m.group() for m in MONEY_RE.finditer("02/17 .32 Gumball 1.32 v2.10.05 x.99")], [".32", "1.32"])


class TestChecking(Base):
    def test_clean_parse_ties_out(self):
        stmt = parse_pdf(self.pdf(checking_lines()))
        rep = validate(stmt)
        self.assertTrue(rep.ok, rep.problems)
        self.assertEqual(rep.warnings, [])
        self.assertEqual(len(stmt.transactions), 5)  # daily balance table NOT parsed
        self.assertEqual((stmt.opening_cents, stmt.closing_cents), (100000, 279625))
        self.assertEqual(stmt.period_start, date(2026, 1, 1))

    def test_signs_and_multiline(self):
        stmt = parse_pdf(self.pdf(checking_lines()))
        by_desc = {t.description: t.amount_cents for t in stmt.transactions}
        self.assertEqual(by_desc["PAYROLL DEPOSIT ACME CORP"], 250000)
        self.assertEqual(by_desc["GROCERY MART #123"], -8417)
        self.assertTrue(any(d.endswith("CONFIRMATION 998877") for d in by_desc))

    def test_multipage_with_repeated_headers(self):
        stmt = parse_pdf(self.pdf(checking_lines(extra_coffees=100, closing="$2,346.25")))
        self.assertEqual(max(t.page for t in stmt.transactions), 3)
        rep = validate(stmt)
        self.assertTrue(rep.ok, rep.problems)
        self.assertEqual(rep.warnings, [])

    def test_wrong_closing_balance_rejected(self):
        rep = validate(parse_pdf(self.pdf(checking_lines(closing="$2,796.26"))))
        self.assertFalse(rep.ok)
        self.assertIn("balance mismatch", rep.problems[0])
        self.assertEqual(rep.difference_cents, 1)

    def test_missed_transaction_detected_by_exact_amount(self):
        # statement says one thing, we "lose" the $120 line: diff must equal that line
        rep = validate(parse_pdf(self.pdf(checking_lines(drop="01/05 ELECTRIC"))))
        self.assertFalse(rep.ok)
        self.assertEqual(rep.difference_cents, -12000)

    def test_unparseable_date_line_is_a_hard_failure(self):
        rep = validate(parse_pdf(self.pdf(checking_lines(bad_line="01/21 MYSTERY VENDOR 12,3.4"))))
        self.assertFalse(rep.ok)
        self.assertTrue(any("date-led line not parsed" in p for p in rep.problems))


class TestCard(Base):
    def test_year_inference_across_december_january(self):
        stmt = parse_pdf(self.pdf(card_lines()))
        dates = {t.description.split()[0]: t.posted for t in stmt.transactions}
        self.assertEqual(dates["PAYMENT"], date(2025, 12, 20))
        self.assertEqual(dates["RESTAURANT"], date(2026, 1, 3))

    def test_card_balance_semantics(self):
        stmt = parse_pdf(self.pdf(card_lines()))
        rep = validate(stmt)
        self.assertTrue(rep.ok, rep.problems)
        self.assertEqual(rep.warnings, [])
        amounts = {t.description.split()[0]: t.amount_cents for t in stmt.transactions}
        self.assertEqual(amounts["PAYMENT"], 50000)   # payment = inflow
        self.assertEqual(amounts["AMAZON"], -4599)    # purchase = outflow
        self.assertEqual(stmt.transactions[2].description, "RESTAURANT XYZ NEW YORK NY")


class TestRegistryAndDedupe(Base):
    def test_unknown_statement_has_no_parser(self):
        with self.assertRaises(NoParserError):
            parse_pdf(self.pdf(["SOME OTHER BANK", "01/02 THING 5.00"]))

    def test_identical_same_day_charges_stay_distinct_and_stable(self):
        stmt = parse_pdf(self.pdf(checking_lines(extra_coffees=2, closing="$2,787.25")))
        hashes = row_hashes("acct1", stmt.transactions)
        self.assertEqual(len(hashes), len(set(hashes)))
        again = row_hashes("acct1", parse_pdf(self.pdf(checking_lines(extra_coffees=2, closing="$2,787.25"))).transactions)
        self.assertEqual(hashes, again)
        self.assertNotEqual(hashes, row_hashes("acct2", stmt.transactions))


if __name__ == "__main__":
    unittest.main()
