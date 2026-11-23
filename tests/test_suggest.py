import contextlib
import io
import os
import re
import tempfile
import unittest
from datetime import date

from checksum import suggest as sg
from checksum.cli import main as cli_main
from checksum.extract import extract_lines
from checksum.generic import parse_lines
from checksum.models import AccountKind
from checksum.validate import validate
from tests.fixtures import (card_lines, checking_lines, render, signed_running_balance_lines,
                            titlecase_lines, two_date_card_lines)


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = t.name

    def lines_for(self, text_lines, name="s.pdf"):
        path = os.path.join(self.tmp, name)
        render(text_lines, path)
        return extract_lines(path), path

    def roundtrip(self, text_lines):
        """Suggest -> execute the generated module text -> parse the same statement with it."""
        lines, _ = self.lines_for(text_lines)
        s = sg.suggest_config(lines)
        ns = {"__name__": "checksum.institutions.draft"}
        code = s.module_text.replace("from ..generic", "from checksum.generic").replace("from ..models", "from checksum.models")
        exec(compile(code, "<draft>", "exec"), ns)
        stmt = parse_lines(lines, ns["CONFIG"])
        return s, stmt, validate(stmt)


class TestSuggestRoundTrips(Base):
    def assert_verified(self, text_lines):
        s, stmt, rep = self.roundtrip(text_lines)
        self.assertTrue(s.verified, s.notes)
        self.assertTrue(rep.ok, rep.problems)          # the *generated text*, not just the in-memory config
        self.assertEqual(rep.warnings, [])
        return s, stmt

    def test_sectioned_bank_with_ignored_daily_table(self):
        s, stmt = self.assert_verified(checking_lines())
        self.assertEqual(s.config.kind, AccountKind.BANK)
        self.assertEqual(len(stmt.transactions), 5)
        self.assertEqual([x.sign for x in s.config.sections], [1, -1, None])
        self.assertFalse(s.config.sections[2].active)

    def test_card_with_year_wrap_and_multiline(self):
        s, stmt = self.assert_verified(card_lines())
        self.assertEqual(s.config.kind, AccountKind.CARD)
        self.assertEqual(stmt.transactions[1].posted, date(2025, 12, 28))
        self.assertTrue(any(t.description.endswith("NEW YORK NY") for t in stmt.transactions))

    def test_signed_amounts_with_running_balance_column(self):
        s, stmt = self.assert_verified(signed_running_balance_lines())
        self.assertEqual(s.config.amount_index, -2)
        self.assertEqual(s.config.sections, [])
        self.assertEqual(sorted(t.amount_cents for t in stmt.transactions), [-120000, -12000, -8417, 250000])

    def test_title_case_headers(self):
        s, stmt = self.assert_verified(titlecase_lines())
        self.assertEqual(len(stmt.transactions), 5)
        self.assertEqual(sum(t.amount_cents for t in stmt.transactions), 239765 - 50000)

    def test_two_date_card_uses_posting_date_and_card_signs(self):
        s, stmt = self.assert_verified(two_date_card_lines())
        self.assertTrue(s.config.use_second_date)
        self.assertEqual(s.config.kind, AccountKind.CARD)
        by = {t.description.split()[0]: t for t in stmt.transactions}
        self.assertEqual(by["GAS"].amount_cents, -4000)        # purchase printed positive -> money out
        self.assertEqual(by["PAYMENT"].amount_cents, 30000)    # payment printed negative -> money in
        self.assertEqual(by["GAS"].posted, date(2025, 12, 20))  # second (posting) date

    def test_multipage_boilerplate_becomes_skip_patterns(self):
        s, stmt = self.assert_verified(checking_lines(extra_coffees=100, closing="$2,346.25"))
        self.assertEqual(len(stmt.transactions), 105)
        self.assertIn(r"Page \d+ of \d+", s.config.skip.pattern)
        self.assertTrue(all("continued" not in t.description for t in stmt.transactions))


class TestSuggestHonesty(Base):
    def test_wrong_closing_balance_is_not_verified(self):
        lines, _ = self.lines_for(checking_lines(closing="$9,999.99"))
        s = sg.suggest_config(lines)
        self.assertFalse(s.verified)
        self.assertTrue(any("No interpretation" in n for n in s.notes))

    def test_balance_label_followed_by_masked_account_number_is_skipped(self):
        text = checking_lines()
        text.insert(2, "Ending Balance 1234******")  # e.g. an account summary that reuses the label
        lines = [(1, i, t) for i, t in enumerate(text, 1)]
        s = sg.suggest_config(lines)
        self.assertEqual(s.statement.closing_cents, 279625)
        self.assertTrue(s.verified, s.notes)

    def test_garbage_text_does_not_crash(self):
        lines, _ = self.lines_for(["hello world", "this is not a statement"])
        s = sg.suggest_config(lines)
        self.assertFalse(s.verified)
        self.assertIn("CONFIG = StatementConfig(", s.module_text)

    def test_notes_always_tell_user_to_spot_check_direction(self):
        lines, _ = self.lines_for(checking_lines())
        notes = " ".join(sg.suggest_config(lines).notes)
        self.assertIn("Spot-check", notes)

    def test_detect_line_with_digits_is_flagged(self):
        lines, _ = self.lines_for(["ACME BANK ACCT 12", *checking_lines()[1:]])
        self.assertTrue(any("digits" in n for n in sg.suggest_config(lines).notes))

    def test_generated_text_uses_raw_strings(self):
        lines, _ = self.lines_for(checking_lines())
        text = sg.suggest_config(lines).module_text
        self.assertIn('re.compile(r"ACME CREDIT UNION", I)', text)
        self.assertNotIn("\\\\s", text)   # no double-escaped regexes


class TestHelpers(unittest.TestCase):
    def test_lit_falls_back_to_repr_when_unsafe(self):
        self.assertEqual(sg._lit('a"b'), repr('a"b'))
        self.assertEqual(sg._lit("ab\\"), repr("ab\\"))
        self.assertEqual(sg._lit(r"a\sb"), 'r"a\\sb"')

    def test_slug(self):
        self.assertEqual(sg._slug("Acme Credit Union (checking)"), "acme_credit_union_checking")
        self.assertEqual(sg._slug("!!!"), "draft")

    def test_guess_state(self):
        g = sg._guess_state
        self.assertEqual(g("DEPOSITS AND CREDITS", AccountKind.BANK), "in")
        self.assertEqual(g("Checks and Withdrawals", AccountKind.BANK), "out")
        self.assertEqual(g("Daily Balance Summary", AccountKind.BANK), "inactive")
        self.assertEqual(g("Payments", AccountKind.CARD), "in")
        self.assertEqual(g("Electronic Payments", AccountKind.BANK), "out")


class TestCli(Base):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli_main([str(a) for a in args])
        return code, out.getvalue(), err.getvalue()

    def test_parse_ok_and_rejected_and_no_parser(self):
        _, ok = self.lines_for(checking_lines(), "ok.pdf")
        _, bad = self.lines_for(checking_lines(closing="$1.00"), "bad.pdf")
        _, other = self.lines_for(["SOMEWHERE ELSE", "01/02 THING 5.00"], "other.pdf")
        self.assertEqual(self.run_cli("parse", ok, "--show")[0], 0)
        self.assertEqual(self.run_cli("parse", bad)[0], 1)
        code, _, err = self.run_cli("parse", other)
        self.assertEqual(code, 2)
        self.assertIn("suggest", err)

    def test_suggest_prints_module_and_reports_status_on_stderr(self):
        _, path = self.lines_for(titlecase_lines())
        code, out, err = self.run_cli("suggest", path)
        self.assertEqual(code, 0)
        self.assertIn("CONFIG = StatementConfig(", out)
        self.assertIn("VERIFIED", err)

    def test_suggest_install_writes_local_file_once(self):
        import checksum.institutions as inst
        _, path = self.lines_for(titlecase_lines())
        name = "zz_test_bank"
        dest = os.path.join(inst.__path__[0], f"local_{name}.py")
        self.addCleanup(lambda: os.path.exists(dest) and os.remove(dest))
        self.assertEqual(self.run_cli("suggest", path, "--name", name, "--install")[0], 0)
        self.assertTrue(os.path.exists(dest))
        code, _, err = self.run_cli("suggest", path, "--name", name, "--install")
        self.assertEqual(code, 1)
        self.assertIn("exists", err)
        self.assertEqual(self.run_cli("suggest", path, "--name", name, "--install", "--force")[0], 0)


if __name__ == "__main__":
    unittest.main()
