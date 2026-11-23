import os
import re
import time
import unittest
from pathlib import Path
from unittest import mock

from checksum.config import ConfigError, SheetConfig
from checksum.web import PENDING_MAX, create_app
from tests.fixtures import card_lines, checking_lines, credit_union_pages, render_pages
from tests.test_web import TOKEN, Base as WebBase


class Base(WebBase):
    def setUp(self):
        super().setUp()
        self.csv = Path(self.tmp) / "csv"
        self.csv.mkdir()
        self.cfg = SheetConfig(source="csv", csv_dir=self.csv, default_year=2026)
        self.app = create_app(TOKEN, db_path=self.db, config_loader=lambda: self.cfg)
        self.client = self.app.test_client()
        self.csrf = self.login()

    def post(self, url, data=None, csrf=None, **kw):
        form = {"csrf_token": self.csrf if csrf is None else csrf, **(data or {})}
        return self.client.post(url, data=form, **kw)

    def add_account(self, name="Joint checking", kind="bank", owner="joint", **extra):
        return self.post("/accounts", {"name": name, "institution": "ACME", "kind": kind, "owner": owner, **extra})

    def analyze(self, lines):
        html = self.upload(self.pdf(lines), csrf=self.csrf).get_data(as_text=True)
        m = re.search(r'name="pending_id" value="([^"]+)"', html)
        return html, (m.group(1) if m else None)


class TestMultiAccountImport(Base):
    def upload_cu(self, **kw):
        path = os.path.join(self.tmp, "cu.pdf")
        render_pages(credit_union_pages(**kw), path)
        with open(path, "rb") as f:
            html = self.upload(f.read(), filename="cu.pdf", csrf=self.csrf).get_data(as_text=True)
        pids = set(re.findall(r'name="pending_id" value="([^"]+)"', html))
        self.assertLessEqual(len(pids), 1)  # one pending entry per upload, not per account
        return html, (pids.pop() if pids else None)

    def import_part(self, pid, part, account_id, **extra):
        return self.post("/import/confirm", {"pending_id": pid, "part": str(part), "account_id": str(account_id), **extra})

    def test_each_account_gets_its_own_import_and_the_page_comes_back(self):
        self.add_account("Checking", last4="0004")  # id 1
        self.add_account("Savings")                  # id 2
        html, pid = self.upload_cu()
        self.assertIn("This PDF holds 4 account statements;", html)
        self.assertIn("4 of them tie out.", html)
        self.assertEqual(len(re.findall(r'name="part" value="\d"', html)), 3)  # the 3 share accounts (no card account yet)
        self.assertIn("No credit-card accounts exist yet", html)
        self.assertIn(f"/import/{pid}\">come back to this page", html)
        # The checking statement defaults to the account whose last4 is its printed id.
        self.assertRegex(html, r'id="account_id_2"[^>]*><option value="1" selected>')

        r = self.import_part(pid, 2, 1)
        body = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn("Imported</strong> 3 new transaction(s)", body)
        self.assertIn(f"/import/{pid}", body)  # back to the other accounts
        self.assertEqual(self.import_part(pid, 2, 1).status_code, 400)  # that part is done

        view = self.client.get(f"/import/{pid}").get_data(as_text=True)
        self.assertEqual(len(re.findall(r'name="part" value="\d"', view)), 2)
        self.assertIn('Imported</strong> 3 new transaction(s) into\n      <a href="/accounts/1">Checking</a>', view)

        self.assertEqual(self.import_part(pid, 1, 2).status_code, 200)
        r = self.import_part(pid, 3, 2)  # same account, same period: offered as a replace, not doubled
        self.assertEqual(r.status_code, 409)
        self.assertIn('name="part" value="3"', r.get_data(as_text=True))
        self.add_account("Savings 2")  # id 3
        self.assertEqual(self.import_part(pid, 3, 3).status_code, 200)
        self.assertEqual(self.client.get(f"/import/{pid}").status_code, 200)  # kept: the card is still importable

    def test_only_balanced_accounts_are_importable(self):
        self.add_account("Checking")
        html, pid = self.upload_cu(checking_closing="2,809.76")
        self.assertIn("3 of them tie out.", html)
        self.assertIn("Rejected: do not import this account.", html)
        self.assertNotIn('name="part" value="2"', html)
        self.assertEqual(self.import_part(pid, 2, 1).status_code, 400)


class TestAccounts(Base):
    def test_create_list_and_detail(self):
        r = self.add_account(last4="1234")
        self.assertEqual(r.status_code, 302)
        html = self.client.get("/accounts").get_data(as_text=True)
        self.assertIn("Joint checking", html)
        self.assertIn("1234", html)
        self.assertIn("nothing imported", html)
        self.assertEqual(self.client.get("/accounts/1").status_code, 200)
        self.assertEqual(self.client.get("/accounts/99").status_code, 404)

    def test_validation_errors_are_shown_and_values_never_trusted(self):
        self.add_account()
        for data, word in ((dict(name="Joint checking"), "already exists"), (dict(name="X", last4="12345"), "four digits"),
                           (dict(name="X", kind="wallet"), "kind"), (dict(name="X", owner="boss"), "Owner"), (dict(name=""), "1-60")):
            r = self.add_account(**{"name": "Y", **data}) if "name" not in data else self.post(
                "/accounts", {"institution": "A", "kind": "bank", "owner": "me", **data})
            self.assertEqual(r.status_code, 400, data)
            self.assertIn(word, r.get_data(as_text=True), data)

    def test_account_names_are_escaped(self):
        self.add_account(name="<b>x</b>")
        self.assertNotIn("<b>x</b>", self.client.get("/accounts").get_data(as_text=True))

    def test_csrf_required(self):
        self.assertEqual(self.post("/accounts", {"name": "X", "kind": "bank", "owner": "me"}, csrf="bad").status_code, 403)


class TestImportFlow(Base):
    def test_no_matching_account_explains_instead_of_offering_import(self):
        html, pid = self.analyze(checking_lines())
        self.assertIsNone(pid)  # no form, so no pending id is ever shown
        self.assertIn("No bank accounts exist yet", html)
        self.assertNotIn('action="/import/confirm"', html)
        self.add_account("Visa", kind="card")
        html, _ = self.analyze(checking_lines())
        self.assertIn("No bank accounts exist yet", html)  # a card account doesn't qualify for a bank statement

    def test_import_end_to_end(self):
        self.add_account()
        self.add_account("Visa", kind="card")
        html, pid = self.analyze(checking_lines())
        self.assertIn("Joint checking (joint)", html)
        self.assertNotIn("Visa (", html)  # only accounts of the right kind are offered
        r = self.post("/import/confirm", {"pending_id": pid, "account_id": "1"})
        body = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn("Imported", body)
        self.assertIn("5 new transaction(s)", body)
        stmt = self.client.get("/statements/1").get_data(as_text=True)
        self.assertIn("GROCERY MART #123", stmt)
        self.assertIn("-$84.17", stmt)
        self.assertIn("2026-01-01 to 2026-01-31", self.client.get("/accounts/1").get_data(as_text=True))
        self.assertIn("1</td>", self.client.get("/accounts").get_data(as_text=True))  # statement count on the accounts page

    def test_pending_is_consumed_and_duplicate_offers_replace(self):
        self.add_account()
        _, pid = self.analyze(checking_lines())
        self.assertEqual(self.post("/import/confirm", {"pending_id": pid, "account_id": "1"}).status_code, 200)
        self.assertEqual(self.post("/import/confirm", {"pending_id": pid, "account_id": "1"}).status_code, 400)  # gone
        _, pid2 = self.analyze(checking_lines())
        r = self.post("/import/confirm", {"pending_id": pid2, "account_id": "1"})
        self.assertEqual(r.status_code, 409)
        self.assertIn("already imported", r.get_data(as_text=True))
        self.assertIn('name="replace" value="1"', r.get_data(as_text=True))
        r = self.post("/import/confirm", {"pending_id": pid2, "account_id": "1", "replace": "1"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("Imported", r.get_data(as_text=True))
        self.assertEqual(len(re.findall(r"/statements/\d+", self.client.get("/accounts/1").get_data(as_text=True))), 1)  # replaced, not doubled

    def test_rejected_and_unknown_layouts_never_get_a_pending_id(self):
        _, pid = self.analyze(checking_lines(closing="$1.00"))
        self.assertIsNone(pid)

    def test_crafted_requests_are_refused(self):
        self.add_account()
        self.add_account("Visa", kind="card")
        _, pid = self.analyze(checking_lines())
        self.assertEqual(self.post("/import/confirm", {"pending_id": pid, "account_id": "2"}).status_code, 400)  # kind mismatch
        self.assertEqual(self.post("/import/confirm", {"pending_id": pid, "account_id": "999"}).status_code, 400)
        self.assertEqual(self.post("/import/confirm", {"pending_id": pid, "account_id": "abc"}).status_code, 400)
        self.assertEqual(self.post("/import/confirm", {"pending_id": "made-up", "account_id": "1"}).status_code, 400)
        self.assertEqual(self.post("/import/confirm", {"pending_id": pid, "account_id": "1"}, csrf="bad").status_code, 403)
        self.assertEqual(self.client.get("/statements/1").status_code, 404)  # nothing was stored by any of those

    def test_pending_expires(self):
        self.add_account()
        _, pid = self.analyze(checking_lines())
        with mock.patch("checksum.web.time.time", return_value=time.time() + 16 * 60):
            r = self.post("/import/confirm", {"pending_id": pid, "account_id": "1"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("expired", r.get_data(as_text=True))

    def test_pending_cache_is_capped(self):
        self.add_account()
        pids = [self.analyze(checking_lines())[1] for _ in range(PENDING_MAX + 2)]
        self.assertEqual(self.post("/import/confirm", {"pending_id": pids[0], "account_id": "1"}).status_code, 400)  # evicted
        self.assertEqual(self.post("/import/confirm", {"pending_id": pids[-1], "account_id": "1"}).status_code, 200)

    def test_card_statement_into_card_account(self):
        self.add_account("Visa", kind="card", owner="me")
        _, pid = self.analyze(card_lines())
        self.assertEqual(self.post("/import/confirm", {"pending_id": pid, "account_id": "1"}).status_code, 200)

    def test_delete_statement(self):
        self.add_account()
        _, pid = self.analyze(checking_lines())
        self.post("/import/confirm", {"pending_id": pid, "account_id": "1"})
        self.assertEqual(self.post("/statements/1/delete", csrf="bad").status_code, 403)
        r = self.post("/statements/1/delete")
        self.assertEqual((r.status_code, r.headers["Location"]), (302, "/accounts/1"))
        self.assertEqual(self.client.get("/statements/1").status_code, 404)

    def test_imported_transactions_are_escaped(self):
        self.add_account()
        evil = checking_lines()
        evil[evil.index("01/03 GROCERY MART #123 84.17")] = "01/03 <IMG SRC=X ONERROR=ALERT(1)> 84.17"
        _, pid = self.analyze(evil)
        self.post("/import/confirm", {"pending_id": pid, "account_id": "1"})
        html = self.client.get("/statements/1").get_data(as_text=True)
        self.assertNotIn("<IMG", html)
        self.assertIn("&lt;IMG", html)


class TestSheetPages(Base):
    def write_csv(self, name="Jan 2026", text="Day,Amount,Category,Vendor\n5,12.50,Food,Deli\nx,1,Food,Bad\n"):
        (self.csv / f"{name}.csv").write_text(text)

    def test_unconfigured_shows_guidance_and_no_sync_button(self):
        def nope():
            raise ConfigError("No config file at /x. Create one with: python -m checksum sheet init")
        app = create_app(TOKEN, db_path=self.db, config_loader=nope)
        c = app.test_client()
        c.get(f"/?token={TOKEN}")
        html = c.get("/sheet").get_data(as_text=True)
        self.assertIn("sheet init", html)
        self.assertNotIn("Sync now", html)

    def test_sync_flow_pages_and_escaping(self):
        self.write_csv(text="Day,Amount,Category,Vendor\n5,12.50,Food,<script>alert(1)</script>\nx,1,Food,Bad\n")
        self.write_csv("Summary", "whatever\n")
        html = self.client.get("/sheet").get_data(as_text=True)
        self.assertIn("Sync now", html)
        self.assertIn("Nothing synced yet", html)
        html = self.post("/sheet/sync").get_data(as_text=True)
        self.assertIn("1 tab(s) read", html)
        self.assertIn("Summary", html)
        self.assertIn("1 row(s) to review", html)
        self.assertIn("not a recognizable date", self.client.get("/sheet/issues").get_data(as_text=True))
        tab = self.client.get("/sheet/tab?name=Jan 2026").get_data(as_text=True)
        self.assertIn("-$12.50", tab)
        self.assertNotIn("<script>alert", tab)
        self.assertIn("&lt;script&gt;", tab)
        self.assertEqual(self.client.get("/sheet/tab?name=Nope").status_code, 404)
        self.assertIn("Jan 2026", self.client.get("/sheet").get_data(as_text=True))

    def test_sync_error_is_displayed_not_raised(self):
        self.cfg = SheetConfig(source="csv", csv_dir=self.csv / "missing")
        html = self.post("/sheet/sync").get_data(as_text=True)
        self.assertIn("Sync failed", html)
        self.assertIn("does not exist", html)

    def test_sync_needs_csrf_and_force_flag_is_passed(self):
        self.assertEqual(self.post("/sheet/sync", csrf="bad").status_code, 403)
        with mock.patch("checksum.web.sync_sheet") as m:
            m.side_effect = lambda src, st, cfg, force: __import__("checksum.sheets", fromlist=["x"]).SyncReport("x")
            self.post("/sheet/sync", {"force": "1"})
            self.assertTrue(m.call_args.kwargs["force"])
            self.post("/sheet/sync")
            self.assertFalse(m.call_args.kwargs["force"])

    def test_pages_have_no_external_requests_scripts_or_inline_styles(self):
        self.add_account()
        self.write_csv()
        self.post("/sheet/sync")
        for url in ("/", "/accounts", "/accounts/1", "/sheet", "/sheet/tab?name=Jan 2026"):
            html = self.client.get(url).get_data(as_text=True)
            self.assertNotRegex(html, r"https?://(?!localhost|127\.0\.0\.1)", url)
            self.assertNotIn("<script", html.lower(), url)
            self.assertNotRegex(html, r'\sstyle="', url)


class TestIsolation(Base):
    def test_tests_never_touch_the_real_data_directory(self):
        self.add_account()
        self.assertTrue(os.path.exists(self.db))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "home")))  # CHECKSUM_HOME stayed untouched


if __name__ == "__main__":
    unittest.main()


class TestAutoSync(Base):
    """Opening the Overview pulls a stale Google spending log; CSV folders are never synced automatically."""

    class FakeSource:
        name = "google-folder:fake"

        def __init__(self, fail=None):
            self.fail, self.listed = fail, 0

        def list_tabs(self):
            self.listed += 1
            if self.fail:
                from checksum.sheets import SourceError
                raise SourceError(self.fail)
            return ["October - Budget"]

        def read_tabs(self, tabs):
            return {"October - Budget": [["Date", "Cost", "Merchant"], ["5", "12.00", "Cafe"]]}

        def year_hint(self, tab):
            return 2026

    def app_with(self, source, kind="google"):
        cfg = SheetConfig(source=kind, folder_id="F" * 25, csv_dir=self.csv, default_year=2026)
        app = create_app(TOKEN, db_path=self.db, config_loader=lambda: cfg, source_factory=lambda c: source)
        c = app.test_client()
        c.get(f"/?token={TOKEN}")  # sign in without following the redirect to the Overview
        return c

    def test_stale_google_log_is_synced_once_then_left_alone(self):
        src = self.FakeSource()
        c = self.app_with(src)
        html = c.get("/").get_data(as_text=True)
        self.assertIn("Spending log synced just now.", html)
        self.assertIn("1 tab(s) checked, 1 updated", html)
        self.assertEqual(src.listed, 1)
        self.assertNotIn("synced just now", c.get("/").get_data(as_text=True))  # fresh: not again
        self.assertEqual(src.listed, 1)
        self.assertIn("It also syncs on its own", c.get("/sheet").get_data(as_text=True))

    def test_failure_is_shown_and_not_retried_every_load(self):
        src = self.FakeSource(fail="The Google Drive API isn't enabled for your Google Cloud project.")
        c = self.app_with(src)
        html = c.get("/").get_data(as_text=True)
        self.assertIn("The last spending-log sync failed: The Google Drive API isn&#39;t enabled", html)
        c.get("/")
        self.assertEqual(src.listed, 1)

    def test_csv_folders_are_not_synced_automatically(self):
        src = self.FakeSource()
        c = self.app_with(src, kind="csv")
        self.assertIn("never been synced", c.get("/").get_data(as_text=True))
        self.assertEqual(src.listed, 0)
