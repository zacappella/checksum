"""Copying the spending log kept in Checksum into a "Checksum" tab of each month's Google Sheet, against a fake Google.
Synthetic data only."""
import json
import threading
from dataclasses import replace
from datetime import date
from urllib.parse import unquote

from checksum import log_export
from checksum.config import SheetConfig
from checksum.sheets import API, DRIVE_API, SHEET_MIME, XLSX_MIME, sync_sheet
from checksum.store import Store
from checksum.web import create_app
from tests.test_log import LogBase
from tests.test_web_store import TOKEN


class Resp:
    def __init__(self, code, data):
        self.status_code, self._data = code, data

    def json(self):
        return self._data


class FakeGoogle:
    """A Drive folder "Budget" with a 2026 year folder: October and November as Google Sheets, September as Excel."""

    def __init__(self, can_write=True):
        self.can_write = can_write
        self.folders = {"root": [{"id": "y2026", "name": "2026", "mimeType": "application/vnd.google-apps.folder"}],
                        "y2026": [{"id": "s-oct", "name": "October", "mimeType": SHEET_MIME},
                                  {"id": "s-nov", "name": "November", "mimeType": SHEET_MIME},
                                  {"id": "x-sep", "name": "September.xlsx", "mimeType": XLSX_MIME}]}
        self.tabs = {"s-oct": {"Budget": [["Date", "Cost", "Merchant"], ["3", "10.00", "Typed on the phone"]]},
                     "s-nov": {"Sheet1": []}}  # a new, blank Google Sheet
        self.writes = []

    def get(self, url, params=None, timeout=None):  # Drive listing (read-only)
        assert url == DRIVE_API
        folder = params["q"].split("'")[1]
        return Resp(200, {"files": self.folders.get(folder, [])})

    def request(self, method, url, params=None, json=None, timeout=None):
        sid, _, rest = url[len(API) + 1:].partition("/")
        sid = sid.split(":")[0]
        if method == "GET" and "/values/" in url:
            return Resp(200, {"values": self.tabs[sid].get(unquote(rest).split("/")[1].split("!")[0], [])})
        if method == "GET":
            return Resp(200, {"sheets": [{"properties": {"title": t, "sheetId": i}} for i, t in enumerate(self.tabs[sid])]})
        if not self.can_write:
            return Resp(403, {"error": {"message": "The caller does not have permission"}})
        if url.endswith(":batchUpdate") and "deleteSheet" in json["requests"][0]:
            del self.tabs[sid][list(self.tabs[sid])[json["requests"][0]["deleteSheet"]["sheetId"]]]
        elif url.endswith(":batchUpdate"):
            self.tabs[sid][json["requests"][0]["addSheet"]["properties"]["title"]] = []
        elif rest.endswith(":clear"):
            self.tabs[sid][unquote(rest).split("/")[1].split("!")[0]] = []
        else:
            self.tabs[sid][unquote(rest).split("/")[1].split("!")[0]] = json["values"]
            self.writes.append(sid)
        return Resp(200, {})


class TestExport(LogBase):
    def setUp(self):
        super().setUp()
        self.cfg = SheetConfig(source="google", folder_id="root", default_year=2026, write_log=True,
                               income_categories=("Income",))
        self.google = FakeGoogle()
        with Store(self.db) as st:
            st.add_log_entry(date(2026, 10, 5), -45000, "Grocer", "Groceries", "big shop")
            st.add_log_entry(date(2026, 10, 1), -4000, "Gym", "Fees", day_known=False)
            st.add_log_entry(date(2026, 10, 25), 50000, "Northwind", "Income")
            st.add_log_entry(date(2026, 9, 9), -3000, "Bookshop", "Books")  # September is an Excel file
            st.set_setting("log_started", "2026-09-01")

    def test_months_are_written_to_their_sheets_tab(self):
        with Store(self.db) as st:
            status = log_export.export(st, self.cfg, self.google)
        self.assertIsNone(status["error"])
        self.assertEqual(status["written"], ["October", "November"])  # November: written empty (nothing logged)
        self.assertEqual(status["excel"], ["September"])
        rows = self.google.tabs["s-oct"]["Checksum"]
        self.assertEqual(rows[0], ["Date", "Cost", "Merchant", "Category", "Payment", "Notes"])
        self.assertEqual(rows[1:4], [["Monthly", 40.0, "Gym", "Fees", "", ""],
                                     [5, 450.0, "Grocer", "Groceries", "", "big shop"],
                                     [25, "", "Northwind", "Income", 500.0, ""]])  # money in under Payment
        self.assertIn(["Total spent:", 490.0], rows)
        self.assertEqual(self.google.tabs["s-oct"]["Budget"][1][2], "Typed on the phone")  # your tab isn't touched
        self.assertEqual(list(self.google.tabs["s-nov"]), ["Checksum"])  # a new Sheet's empty Sheet1 is removed

    def test_a_sheet1_with_anything_in_it_is_kept(self):
        self.google.tabs["s-nov"]["Sheet1"] = [["", "typed"]]
        with Store(self.db) as st:
            log_export.export(st, self.cfg, self.google)
        self.assertEqual(list(self.google.tabs["s-nov"]), ["Sheet1", "Checksum"])
        self.assertEqual(json.loads(Store(self.db).setting("log_export"))["written"], ["October", "November"])

    def test_the_sync_never_reads_the_copy(self):
        from checksum.sheets import GoogleDriveFolderSource
        with Store(self.db) as st:
            log_export.export(st, self.cfg, self.google)
            src = GoogleDriveFolderSource("root", session=self.google)
            src._tab_titles = lambda sid, mime: list(self.google.tabs.get(sid, {"Sheet1": []}))
            src.read_tabs = lambda names: {n: [] for n in names}
            report = sync_sheet(src, st, self.cfg)
        tabs = [r.tab for r in report.results]
        self.assertIn("October - Budget", tabs)
        self.assertFalse([t for t in tabs + report.ignored_tabs if t.endswith("Checksum")])

    def test_no_write_access_is_explained(self):
        with Store(self.db) as st:
            status = log_export.export(st, self.cfg, FakeGoogle(can_write=False))
        self.assertIn("as an Editor", status["error"])

    def test_missing_sheet_is_reported(self):
        with Store(self.db) as st:
            st.add_log_entry(date(2026, 12, 2), -1000, "Corner Cafe", "Coffee")
            status = log_export.export(st, self.cfg, self.google)
        self.assertEqual(status["missing"], ["2026-12"])

    def test_copied_after_each_change_in_the_app(self):
        self.app = create_app(TOKEN, db_path=self.db, config_loader=lambda: self.cfg, export_session=self.google)
        self.client = self.app.test_client()
        self.csrf = self.login()
        self.add(date="2026-11-03", vendor="Corner Cafe", category="Groceries", amount="4.75")
        for t in threading.enumerate():
            if t.name == "checksum-log-export":
                t.join(10)
        self.assertIn([3, 4.75, "Corner Cafe", "Groceries", "", ""], self.google.tabs["s-nov"]["Checksum"])
        html = self.get("/log", month="2026-11")[1]
        self.assertIn("Copied to Google Sheets", html)
        self.assertIn("September is an Excel file", html)
        self.assertIn("Copy now", html)

    def test_off_unless_turned_on(self):
        self.cfg = replace(self.cfg, write_log=False)
        self.add(date="2026-11-03", vendor="Corner Cafe", category="Groceries", amount="4.75")
        self.assertNotIn("Copy now", self.get("/log", month="2026-11")[1])
