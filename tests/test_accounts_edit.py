"""Editing accounts: store rules, the web form, and `accounts edit`."""
import re
import tempfile
import unittest
from pathlib import Path

from checksum.bulk import import_folder
from checksum.store import Store, StoreError
from tests.fixtures import credit_union_pages, render_pages
from tests.test_bulk_review import CliCase
from tests.test_web_store import Base as WebBase


class TestStore(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)
        self.st = Store(self.dir / "x.db")
        self.addCleanup(self.st.close)
        self.a = self.st.create_account("Maple Credit Union", "Credit union", "bank", "me")

    def test_partial_update_and_clearing_last4(self):
        a = self.st.update_account(self.a.id, institution="Example FCU", last4="0004")
        self.assertEqual((a.name, a.institution, a.kind, a.owner, a.last4),
                         ("Maple Credit Union", "Example FCU", "bank", "me", "0004"))
        self.assertIsNone(self.st.update_account(self.a.id, last4=None).last4)
        self.assertEqual(self.st.update_account(self.a.id, owner="joint", name="  Joint CU ").name, "Joint CU")

    def test_validation(self):
        self.st.create_account("Other", "X", "bank", "me")
        for bad in (dict(name=""), dict(name="Other"), dict(owner="dog"), dict(kind="loan"), dict(last4="12345"),
                    dict(last4="1234567812345678")):
            with self.assertRaises(StoreError, msg=bad):
                self.st.update_account(self.a.id, **bad)
        with self.assertRaises(StoreError):
            self.st.update_account(999, name="x")

    def test_editing_makes_folder_import_find_the_account(self):
        pdfs = self.dir / "pdfs"
        pdfs.mkdir()
        render_pages(credit_union_pages(), str(pdfs / "cu.pdf"))
        status = lambda: {r.statement.split(" 20")[0]: r.status for r in import_folder(self.st, pdfs, dry_run=True)}
        self.assertEqual(status()["Example FCU: CHECKING (ID 0004)"], "no account")
        self.st.update_account(self.a.id, institution="Example FCU", last4="0004")
        self.assertEqual(status()["Example FCU: CHECKING (ID 0004)"], "would import")

    def test_type_is_locked_once_statements_exist(self):
        pdfs = self.dir / "pdfs"
        pdfs.mkdir()
        render_pages(credit_union_pages(), str(pdfs / "cu.pdf"))
        self.st.update_account(self.a.id, institution="Example FCU", last4="0004")
        import_folder(self.st, pdfs)
        with self.assertRaisesRegex(StoreError, "type can't change"):
            self.st.update_account(self.a.id, kind="card")
        self.st.update_account(self.a.id, kind="bank", owner="partner")  # same type is fine


class TestWeb(WebBase):
    def test_edit_form_saves_and_reports_errors(self):
        self.add_account("Maple Credit Union")
        page = self.client.get("/accounts/1").get_data(as_text=True)
        self.assertIn("Edit this account", page)
        self.assertIn('<option value="Example FCU">', page)  # institution suggestions from the configs
        form = {"name": "Everyday Checking", "institution": "Example FCU", "kind": "bank", "owner": "joint", "last4": "0004"}
        r = self.post("/accounts/1/edit", form)
        self.assertEqual((r.status_code, r.headers["Location"]), (302, "/accounts/1?saved=1"))
        page = self.client.get("/accounts/1?saved=1").get_data(as_text=True)
        self.assertIn("Saved.", page)
        self.assertIn("<h1>Everyday Checking</h1>", page)
        self.assertIn("&middot;&middot;&middot;0004", page)
        r = self.post("/accounts/1/edit", {**form, "last4": "12"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("last4 must be exactly four digits", r.get_data(as_text=True))
        self.assertEqual(self.post("/accounts/9/edit", form).status_code, 404)
        self.assertEqual(self.post("/accounts/1/edit", form, csrf="bad").status_code, 403)


class TestCli(CliCase):
    def test_accounts_edit(self):
        self.cli("accounts", "add", "Maple Credit Union", "--institution", "ExampleFCU-ish", "--kind", "bank", "--owner", "me")
        code, out, _ = self.cli("accounts", "edit", "Maple Credit Union", "--institution", "Example FCU", "--last4", "0004")
        self.assertEqual(code, 0)
        self.assertIn("Example FCU, bank, owner: me, last4 0004", out)
        self.assertIn("last4 0004", self.cli("accounts", "edit", "1", "--owner", "joint")[1])
        self.assertNotIn("last4", self.cli("accounts", "edit", "1", "--last4", "")[1])  # "" clears it
        self.assertEqual(self.cli("accounts", "edit", "1")[0], 2)  # nothing to change
        self.assertEqual(self.cli("accounts", "edit", "nope", "--owner", "me")[0], 2)
        code, _, err = self.cli("accounts", "edit", "1", "--last4", "99")
        self.assertEqual(code, 1)
        self.assertIn("four digits", err)


if __name__ == "__main__":
    unittest.main()
