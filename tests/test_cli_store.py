import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from checksum.cli import main as cli_main
from checksum.paths import config_path
from tests.fixtures import card_lines, checking_lines, render, titlecase_lines


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name)
        self.home = self.tmp / "home"
        p = mock.patch.dict(os.environ, {"CHECKSUM_HOME": str(self.home)})
        p.start()
        self.addCleanup(p.stop)

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli_main([str(a) for a in args])
        return code, out.getvalue(), err.getvalue()

    def pdf(self, lines, name="s.pdf"):
        path = self.tmp / name
        render(lines, str(path))
        return path


class TestAccountsAndImport(Base):
    def add_account(self, name="Joint checking", kind="bank", owner="joint"):
        return self.run_cli("accounts", "add", name, "--institution", "ACME", "--kind", kind, "--owner", owner)

    def test_account_lifecycle_and_validation(self):
        self.assertEqual(self.run_cli("accounts", "list")[0], 0)
        self.assertEqual(self.add_account()[0], 0)
        code, _, err = self.add_account()
        self.assertEqual(code, 1)
        self.assertIn("already exists", err)
        code, _, err = self.run_cli("accounts", "add", "X", "--institution", "A", "--kind", "bank", "--owner", "me", "--last4", "12345")
        self.assertEqual(code, 1)
        self.assertIn("four digits", err)
        self.assertIn("Joint checking", self.run_cli("accounts", "list")[1])

    def test_import_good_statement_then_duplicate_then_replace(self):
        self.add_account()
        pdf = self.pdf(checking_lines())
        code, out, _ = self.run_cli("import", pdf, "--account", "joint checking")
        self.assertEqual(code, 0)
        self.assertIn("Imported 5 new", out)
        code, _, err = self.run_cli("import", pdf, "--account", "1")
        self.assertEqual((code, "--replace" in err), (1, True))
        self.assertEqual(self.run_cli("import", pdf, "--account", "1", "--replace")[0], 0)
        self.assertIn("1 statement(s), 5 txns", self.run_cli("accounts", "list")[1])

    def test_import_refusals(self):
        self.add_account()
        bad = self.pdf(checking_lines(closing="$1.00"), "bad.pdf")
        code, _, err = self.run_cli("import", bad, "--account", "1")
        self.assertEqual((code, "REJECTED" in err), (1, True))
        self.assertEqual(self.run_cli("import", self.pdf(checking_lines()), "--account", "nobody")[0], 2)
        self.assertEqual(self.run_cli("import", self.pdf(titlecase_lines(), "n.pdf"), "--account", "1")[0], 2)  # no parser
        code, _, err = self.run_cli("import", self.pdf(card_lines(), "c.pdf"), "--account", "1")  # card into a bank account
        self.assertEqual((code, "card statement" in err), (1, True))
        self.assertEqual(self.run_cli("accounts", "list")[1].count("nothing imported"), 1)


class TestSheetCommands(Base):
    def setup_csv(self):
        d = self.tmp / "csv"
        d.mkdir()
        (d / "Jan 2026.csv").write_text("Day,Amount,Category,Vendor\n5,12.50,Food,Deli\nx,1,Food,Bad\n")
        (d / "Summary.csv").write_text("ignored\n")
        self.assertEqual(self.run_cli("sheet", "init")[0], 0)
        cfg = config_path()
        cfg.write_text(cfg.read_text().replace('# csv_dir = "~/Documents/spending-log-csv"', f'csv_dir = "{d}"'))

    def test_init_is_private_and_not_repeatable(self):
        code, out, _ = self.run_cli("sheet", "init")
        self.assertEqual(code, 0)
        self.assertTrue(config_path().exists())
        self.assertEqual(self.run_cli("sheet", "init")[0], 1)

    def test_sync_without_config_points_to_init(self):
        code, _, err = self.run_cli("sheet", "sync")
        self.assertEqual((code, "sheet init" in err), (2, True))

    def test_sync_tabs_and_problems(self):
        self.setup_csv()
        code, out, _ = self.run_cli("sheet", "sync")
        self.assertEqual(code, 0)
        self.assertIn("Jan 2026", out)
        self.assertIn("1 error(s)", out)
        self.assertIn("Ignored (not month tabs): Summary", out)
        self.assertIn("unchanged", self.run_cli("sheet", "sync")[1])
        self.assertIn("1 entries", self.run_cli("sheet", "tabs")[1])
        probs = self.run_cli("sheet", "problems", "--errors-only")[1]
        self.assertIn("row 3", probs)
        self.assertIn("not a recognizable date", probs)

    def test_missing_csv_folder_is_a_clean_error(self):
        self.run_cli("sheet", "init")
        cfg = config_path()
        cfg.write_text(cfg.read_text().replace('# csv_dir = "~/Documents/spending-log-csv"', f'csv_dir = "{self.tmp}/nope"'))
        code, _, err = self.run_cli("sheet", "sync")
        self.assertEqual((code, "does not exist" in err), (1, True))


if __name__ == "__main__":
    unittest.main()
