"""Folder import, database reset, and the month review page. Synthetic statements only."""
import contextlib
import errno
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from checksum.bulk import import_folder
from checksum.cli import main as cli_main
from checksum.store import Store, reset_database
from tests.fixtures import card_lines, checking_lines, credit_union_pages, render, render_pages
from checksum.web import create_app
from tests.test_web import TOKEN
from tests.test_web_store import Base as WebBase


class FolderBase(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)
        self.pdfs = self.dir / "pdfs"
        self.pdfs.mkdir()
        render_pages(credit_union_pages(), str(self.pdfs / "march-cu.pdf"))  # card + 3 share accounts
        render(card_lines(), str(self.pdfs / "visa.pdf"))                     # Example Visa (card)
        render(checking_lines(), str(self.pdfs / "acme.pdf"))                 # ACME checking
        (self.pdfs / "notes.txt").write_text("not a statement")
        (self.pdfs / "broken.pdf").write_bytes(b"%PDF-1.4 garbage")
        self.store = Store(self.dir / "x.db")
        self.addCleanup(self.store.close)


class TestImportFolder(FolderBase):
    def test_creates_accounts_imports_everything_and_reruns_safely(self):
        dry = import_folder(self.store, self.pdfs, create_owner="joint", dry_run=True)
        self.assertEqual(self.store.accounts(), [])  # dry run writes nothing
        self.assertEqual(sum(r.status == "would import" for r in dry), 6)

        res = import_folder(self.store, self.pdfs, create_owner="joint")
        self.assertEqual(sorted(r.status for r in res), ["imported"] * 6 + ["unreadable"])
        self.assertEqual([r.file for r in res if r.status == "unreadable"], ["broken.pdf"])
        accts = {a.name: a for a in self.store.accounts()}
        self.assertEqual(set(accts), {"Example FCU Visa", "Example FCU Regular Share 0001", "Example FCU Checking 0004",
                                      "Example FCU Savings 0007", "Example Visa (card)", "ACME Credit Union (checking)"})
        self.assertEqual(accts["Example FCU Checking 0004"].last4, "0004")
        self.assertEqual(accts["Example FCU Checking 0004"].owner, "joint")
        # Both cards went to their own institution's account, not "the card account".
        self.assertEqual(len(self.store.statements(accts["Example Visa (card)"].id)), 1)
        self.assertEqual(len(self.store.statements(accts["Example FCU Visa"].id)), 1)

        again = import_folder(self.store, self.pdfs)
        self.assertEqual(sorted(r.status for r in again), ["already imported"] * 6 + ["unreadable"])
        preview = import_folder(self.store, self.pdfs, dry_run=True)  # the preview knows what's stored, too
        self.assertEqual(sorted(r.status for r in preview), ["already imported"] * 6 + ["unreadable"])

    def test_without_create_it_matches_existing_accounts_strictly(self):
        self.store.create_account("Checking", "Example FCU", "bank", "me", "0004")
        self.store.create_account("Some card", "Other Bank", "card", "me")  # must NOT receive either card statement
        res = {r.statement.split(" 20")[0]: r for r in import_folder(self.store, self.pdfs)}
        self.assertEqual(res["Example FCU: CHECKING (ID 0004)"].status, "imported")
        self.assertEqual(res["Example FCU: SAVINGS (ID 0007)"].status, "no account")
        self.assertIn("last-4 0007", res["Example FCU: SAVINGS (ID 0007)"].detail)
        self.assertEqual(res["Example Visa (card)"].status, "no account")
        self.assertEqual(res["Example FCU Visa"].status, "no account")

    def test_statements_that_do_not_tie_out_are_reported_not_stored(self):
        render_pages(credit_union_pages(checking_closing="2,809.76"), str(self.pdfs / "march-cu.pdf"))
        res = import_folder(self.store, self.pdfs, create_owner="me")
        bad = [r for r in res if r.status == "rejected"]
        self.assertEqual(len(bad), 1)
        self.assertIn("balance mismatch", bad[0].detail)
        self.assertNotIn("Example FCU Checking 0004", {a.name for a in self.store.accounts()})


class CliCase(FolderBase):
    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, {"CHECKSUM_HOME": str(self.dir / "home")})
        env.start()
        self.addCleanup(env.stop)

    def cli(self, *args, stdin=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            if stdin is not None:
                with mock.patch("sys.stdin", io.StringIO(stdin)), mock.patch("sys.stdin.isatty", return_value=True):
                    code = cli_main(list(args))
            else:
                code = cli_main(list(args))
        return code, out.getvalue(), err.getvalue()


class TestCli(CliCase):
    def test_import_folder_and_reset(self):
        self.assertEqual(self.cli("import-folder", str(self.pdfs), "--create-accounts")[0], 2)  # needs --owner
        code, out, _ = self.cli("import-folder", str(self.pdfs), "--create-accounts", "--owner", "me")
        self.assertEqual(code, 1)  # broken.pdf is unreadable
        self.assertIn("6 imported, 1 unreadable", out)

        code, out, _ = self.cli("reset", stdin="no\n")
        self.assertEqual(code, 1)
        self.assertIn("6 account(s), 6 statement(s)", out)
        self.assertNotIn("can't be rebuilt", out)  # nothing typed in Checksum
        self.assertIn("Cancelled", out)
        self.assertEqual(self.cli("reset")[0], 2)  # not a terminal and no --yes
        code, out, _ = self.cli("reset", stdin="reset\n")
        self.assertEqual(code, 0)
        self.assertIn("Deleted", out)
        self.assertIn("Nothing to reset", self.cli("reset", "--yes")[1])
        self.assertIn("No accounts yet", self.cli("accounts", "list")[1])

    def test_reset_removes_side_files_and_keeps_config(self):
        home = self.dir / "home"
        home.mkdir()
        for name in ("checksum.db", "checksum.db-wal", "checksum.db-shm", "config.toml"):
            (home / name).write_text("x")
        self.assertEqual({p.name for p in reset_database(home / "checksum.db")},
                         {"checksum.db", "checksum.db-wal", "checksum.db-shm"})
        self.assertEqual([p.name for p in home.iterdir()], ["config.toml"])


class TestReviewPage(WebBase):
    def setUp(self):
        super().setUp()
        pdfs = Path(self.tmp) / "pdfs"
        pdfs.mkdir()
        render_pages(credit_union_pages(), str(pdfs / "cu.pdf"))
        with Store(self.db) as st:
            import_folder(st, pdfs, create_owner="me")

    def page(self, query=""):
        r = self.client.get("/review" + query)
        return r.status_code, r.get_data(as_text=True)

    def test_defaults_to_latest_month_across_accounts(self):
        code, html = self.page()
        self.assertEqual(code, 200)
        self.assertIn("<h1>Transactions 2026-03</h1>", html)
        for name in ("Example FCU Checking 0004", "Example FCU Savings 0007", "Example FCU Visa"):
            self.assertIn(name, html)
        self.assertIn("7 transaction(s)", html)
        self.assertIn("GROCERY STORE", html)
        self.assertIn('href="/review"', self.client.get("/").get_data(as_text=True))  # in the nav

    def test_filter_by_account_and_search(self):
        with Store(self.db) as st:
            checking = next(a for a in st.accounts() if a.name.endswith("0004"))
        _, html = self.page(f"?month=2026-03&account={checking.id}")
        self.assertIn("3 transaction(s)", html)
        self.assertNotIn("HARDWARE STORE", html)
        _, html = self.page("?month=2026-03&q=store")
        self.assertIn("2 transaction(s)", html)  # GROCERY STORE and HARDWARE STORE, case-insensitive
        _, html = self.page("?month=2026-03&q=%25")
        self.assertIn("0 transaction(s)", html)  # % is literal, not a wildcard

    def test_bad_input_and_empty_states(self):
        self.assertEqual(self.page("?month=2026-13")[0], 400)
        self.assertEqual(self.page("?month=nope")[0], 400)
        self.assertEqual(self.page("?account=abc")[0], 400)
        code, html = self.page("?month=2025-01")
        self.assertEqual(code, 200)
        self.assertIn("No imported statement ends in 2025-01", html)


class TestReviewEmpty(WebBase):
    def test_nothing_imported(self):
        r = self.client.get("/review")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Nothing imported yet", r.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()


class TestImportFolderPage(WebBase):
    def setUp(self):
        super().setUp()
        self.pdfs = Path(self.tmp) / "statements"
        self.pdfs.mkdir()
        render_pages(credit_union_pages(), str(self.pdfs / "cu.pdf"))

    def test_preview_then_import_then_nothing_new(self):
        r = self.post("/import-folder", {"folder": str(self.pdfs), "create": "1", "owner": "joint", "action": "preview"})
        html = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn("Preview: nothing has been written yet.", html)
        self.assertIn("4 would import.", html)
        self.assertIn("Import 4 statement(s)", html)
        with Store(self.db) as st:
            self.assertEqual(st.accounts(), [])

        html = self.post("/import-folder", {"folder": str(self.pdfs), "create": "1", "owner": "joint",
                                            "action": "import"}).get_data(as_text=True)
        self.assertIn("4 imported.", html)
        with Store(self.db) as st:
            self.assertEqual({a.owner for a in st.accounts()}, {"joint"})
            self.assertEqual(len(st.accounts()), 4)

        html = self.post("/import-folder", {"folder": str(self.pdfs), "action": "preview"}).get_data(as_text=True)
        self.assertIn("4 already imported.", html)
        self.assertNotIn("Import 4 statement(s)", html)

    def test_without_create_unmatched_statements_are_listed(self):
        html = self.post("/import-folder", {"folder": str(self.pdfs), "action": "preview"}).get_data(as_text=True)
        self.assertIn("4 no account.", html)
        self.assertIn("use --create-accounts, or add one", html)

    def test_a_folder_that_cant_be_read_is_explained(self):
        def preview(code):
            with mock.patch("pathlib.Path.iterdir", side_effect=PermissionError(code, "refused")):
                r = self.post("/import-folder", {"folder": str(self.pdfs), "action": "preview"})
            self.assertEqual(r.status_code, 400)
            return r.get_data(as_text=True)

        with mock.patch("checksum.bulk.sys.platform", "darwin"):
            self.assertIn("Files &amp; Folders", preview(errno.EPERM))  # macOS privacy protection
            self.assertIn("can&#39;t be read: refused", preview(errno.EACCES))  # ordinary permissions
        with mock.patch("checksum.bulk.sys.platform", "linux"):
            self.assertNotIn("System Settings", preview(errno.EPERM))

    def test_bad_folder_and_default(self):
        r = self.post("/import-folder", {"folder": str(self.pdfs / "nope"), "action": "preview"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("is not a folder", r.get_data(as_text=True))
        self.assertEqual(self.post("/import-folder", {"folder": str(self.pdfs)}, csrf="bad").status_code, 403)
        app = create_app(TOKEN, db_path=self.db, folder_default=lambda: self.pdfs)
        c = app.test_client()
        self.login(c)
        html = c.get("/import-folder").get_data(as_text=True)
        self.assertIn(f'value="{self.pdfs}"', html)
        self.assertIn('href="/import-folder"', html)  # in the nav

    def test_config_folder_falls_back_to_csv_dir(self):
        from checksum.config import load_statements_folder
        cfg = Path(self.tmp) / "c.toml"
        cfg.write_text('[sheet]\nsource = "csv"\ncsv_dir = "~/sheet-csvs"\n')
        self.assertEqual(load_statements_folder(cfg), Path("~/sheet-csvs").expanduser())
        cfg.write_text('[statements]\nfolder = "/tmp/pdfs"\n[sheet]\ncsv_dir = "~/x"\n')
        self.assertEqual(load_statements_folder(cfg), Path("/tmp/pdfs"))
        cfg.write_text("not = [toml")
        self.assertIsNone(load_statements_folder(cfg))
