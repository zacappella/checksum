import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from checksum import config as cfgmod
from checksum import sheets as sh
from checksum.config import ConfigError, SheetConfig, parse_sheet_config
from checksum.store import Store

SID = "1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-abc"


class TestConfig(unittest.TestCase):
    def test_template_requires_you_to_choose_a_source_location(self):
        with tempfile.TemporaryDirectory() as d:
            p = cfgmod.write_template(Path(d) / "sub" / "config.toml")
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
            with self.assertRaises(ConfigError) as cm:
                cfgmod.load_sheet_config(p)
            self.assertIn("csv_dir", str(cm.exception))
            with self.assertRaises(ConfigError):
                cfgmod.write_template(p)  # never overwrites
            p.write_text(p.read_text().replace('# csv_dir = "~/Documents/spending-log-csv"', 'csv_dir = "~/x"'))
            c = cfgmod.load_sheet_config(p)
            self.assertEqual((c.source, c.spending_sign, c.income_categories), ("csv", "positive", ("Income", "Paycheck")))
            self.assertEqual(c.csv_dir, Path("~/x").expanduser())

    def test_google_config_and_url_extraction(self):
        c = parse_sheet_config({"source": "google", "spreadsheet_id": f"https://docs.google.com/spreadsheets/d/{SID}/edit#gid=0",
                                "credentials_file": "~/k.json", "default_year": 2026, "columns": {"date": "Day"}})
        self.assertEqual((c.spreadsheet_id, c.default_year, c.columns), (SID, 2026, {"date": "Day"}))
        self.assertEqual(parse_sheet_config({"source": "google", "spreadsheet_id": SID, "credentials_file": "k"}).spreadsheet_id, SID)

    def test_rejections(self):
        bad = [({"source": "ftp"}, "source"), ({"source": "google"}, "needs"), ({"source": "csv"}, "csv_dir"),
               ({"source": "csv", "csv_dir": "x", "spending_sign": "sideways"}, "spending_sign"),
               ({"source": "csv", "csv_dir": "x", "bogus": 1}, "Unknown"),
               ({"source": "csv", "csv_dir": "x", "columns": {"color": "Red"}}, "columns"),
               ({"source": "csv", "csv_dir": "x", "default_year": "2026"}, "default_year"),
               ({"source": "csv", "csv_dir": "x", "income_categories": "Income"}, "income_categories"),
               ({"source": "google", "spreadsheet_id": "short", "credentials_file": "k"}, "spreadsheet"),
               ({"source": "csv", "csv_dir": ""}, "path")]
        for data, word in bad:
            with self.assertRaises(ConfigError, msg=data) as cm:
                parse_sheet_config(data)
            self.assertIn(word, str(cm.exception), data)

    def test_missing_and_broken_files(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ConfigError) as cm:
                cfgmod.load_sheet_config(Path(d) / "nope.toml")
            self.assertIn("sheet init", str(cm.exception))
            p = Path(d) / "c.toml"
            p.write_text("this is = = not toml")
            with self.assertRaises(ConfigError):
                cfgmod.load_sheet_config(p)
            p.write_text("[other]\nx = 1\n")
            with self.assertRaises(ConfigError):
                cfgmod.load_sheet_config(p)


class FakeResp:
    def __init__(self, code, body=None):
        self.status_code, self._body = code, body or {}

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, tabs=None, values=None, code=200, raises=None):
        self.tabs, self.values, self.code, self.raises, self.calls = tabs or [], values or {}, code, raises, []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params, timeout))
        if self.raises:
            raise self.raises
        if self.code != 200:
            return FakeResp(self.code, {"error": {"message": "secret-ish detail"}})
        if url.endswith("/values:batchGet"):
            names = [v.strip("'").replace("''", "'") for k, v in params if k == "ranges"]
            return FakeResp(200, {"valueRanges": [{"values": self.values.get(n, [])} for n in names]})
        return FakeResp(200, {"sheets": [{"properties": {"title": t, "sheetType": ty}} for t, ty in self.tabs]})


class TestGoogleSource(unittest.TestCase):
    def source(self, **kw):
        return sh.GoogleSheetsSource(SID, session=FakeSession(**kw))

    def test_list_tabs_only_grid_sheets_and_requests_minimal_fields(self):
        s = self.source(tabs=[("Jan 2026", "GRID"), ("Chart", "OBJECT"), ("Summary", "GRID")])
        self.assertEqual(s.list_tabs(), ["Jan 2026", "Summary"])
        url, params, timeout = s.session.calls[0]
        self.assertEqual(url, f"{sh.API}/{SID}")
        self.assertEqual(params, {"fields": "sheets.properties(title,sheetType)"})
        self.assertEqual(timeout, 30)

    def test_read_tabs_quotes_names_uses_formatted_values_and_stringifies(self):
        s = self.source(values={"Jan 2026": [["Day", "Amount"], [5, 12.5]], "Mom's tab": []})
        out = s.read_tabs(["Jan 2026", "Mom's tab"])
        self.assertEqual(out, {"Jan 2026": [["Day", "Amount"], ["5", "12.5"]], "Mom's tab": []})
        _, params, _ = s.session.calls[0]
        self.assertIn(("ranges", "'Mom''s tab'"), params)
        self.assertIn(("valueRenderOption", "FORMATTED_VALUE"), params)

    def test_batches_requests(self):
        names = [f"T{i}" for i in range(sh.BATCH + 5)]
        s = self.source()
        self.assertEqual(len(s.read_tabs(names)), len(names))
        self.assertEqual(len(s.session.calls), 2)

    def test_short_response_is_an_error(self):
        s = self.source()
        s.session.get = lambda *a, **k: FakeResp(200, {"valueRanges": []})
        with self.assertRaises(sh.SourceError):
            s.read_tabs(["A"])

    def test_http_errors_become_actionable_messages_without_leaking_bodies(self):
        with tempfile.TemporaryDirectory() as d:
            key = Path(d) / "k.json"
            key.write_text(json.dumps({"client_email": "bot@proj.iam.gserviceaccount.com"}))
            for code, word in ((401, "credentials"), (403, "bot@proj.iam.gserviceaccount.com"), (404, "spreadsheet_id"),
                               (429, "rate limit"), (500, "later")):
                s = sh.GoogleSheetsSource(SID, credentials_file=key, session=FakeSession(code=code))
                with self.assertRaises(sh.SourceError) as cm:
                    s.list_tabs()
                self.assertIn(word, str(cm.exception), code)
                self.assertNotIn("secret-ish", str(cm.exception))

    def test_network_failure(self):
        s = self.source(raises=ConnectionError("dns"))
        with self.assertRaises(sh.SourceError) as cm:
            s.list_tabs()
        self.assertIn("internet", str(cm.exception))

    def test_scope_is_read_only(self):
        self.assertTrue(sh.SCOPE.endswith("spreadsheets.readonly"))


class TestKeyFile(unittest.TestCase):
    def test_missing(self):
        with self.assertRaises(sh.SourceError):
            sh.check_key_file(Path("/nonexistent/key.json"))

    def test_inside_a_git_repo_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / ".git").mkdir()
            key = Path(d) / "sub" / "k.json"
            key.parent.mkdir()
            key.write_text("{}")
            with self.assertRaises(sh.SourceError) as cm:
                sh.check_key_file(key)
            self.assertIn("inside a git repository", str(cm.exception))

    @unittest.skipIf(os.name == "nt", "POSIX permissions")
    def test_permissions_warning_only_when_group_or_world_readable(self):
        with tempfile.TemporaryDirectory() as d:
            key = Path(d) / "k.json"
            key.write_text("{}")
            os.chmod(key, 0o644)
            self.assertTrue(any("chmod 600" in w for w in sh.check_key_file(key)))
            os.chmod(key, 0o600)
            self.assertEqual(sh.check_key_file(key), [])

    def test_google_session_reports_missing_library_or_bad_key_clearly(self):
        with tempfile.TemporaryDirectory() as d:
            key = Path(d) / "k.json"
            key.write_text("not a key")
            os.chmod(key, 0o600)
            with self.assertRaises(sh.SourceError) as cm:
                sh.google_session(key)
            msg = str(cm.exception)
            self.assertTrue("isn't installed" in msg or "service-account key" in msg, msg)
            self.assertNotIn("not a key", msg)


CSV_JAN = "Day,Amount,Category,Vendor,Notes\n5,12.50,Food,Joe's Deli,lunch\n6,4.50,Food,Coffee,\n6,4.50,Food,Coffee,\n"


class SyncBase(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.cfg = SheetConfig(source="csv", csv_dir=self.dir, default_year=2026)

    def write(self, name, text):
        (self.dir / f"{name}.csv").write_text(text, encoding="utf-8")

    def sync(self, **kw):
        return sh.sync_sheet(sh.CsvFolderSource(self.dir), self.store, self.cfg, **kw)


class TestCsvSource(SyncBase):
    def test_bom_and_ragged_rows(self):
        (self.dir / "Jan 2026.csv").write_bytes(b"\xef\xbb\xbfDay,Amount,Vendor\n5,1.00\n")
        self.assertEqual(sh.CsvFolderSource(self.dir).read_tabs(["Jan 2026"]), {"Jan 2026": [["Day", "Amount", "Vendor"], ["5", "1.00"]]})

    def test_any_case_of_csv(self):
        """Linux file names are case-sensitive: "Feb 2026.CSV" is a tab too (other files aren't)."""
        (self.dir / "Feb 2026.CSV").write_text("Day,Amount,Vendor\n3,2.00,Cafe\n")
        (self.dir / "notes.txt").write_text("x")
        src = sh.CsvFolderSource(self.dir)
        self.assertEqual(src.list_tabs(), ["Feb 2026"])
        self.assertEqual(src.read_tabs(["Feb 2026"])["Feb 2026"][1], ["3", "2.00", "Cafe"])

    def test_missing_folder_and_oversized_file(self):
        with self.assertRaises(sh.SourceError):
            sh.CsvFolderSource(self.dir / "nope").list_tabs()
        (self.dir / "big.csv").write_text("x")
        old, sh.MAX_CSV_BYTES = sh.MAX_CSV_BYTES, 0
        try:
            with self.assertRaises(sh.SourceError):
                sh.CsvFolderSource(self.dir).read_tabs(["big"])
        finally:
            sh.MAX_CSV_BYTES = old


class TestSync(SyncBase):
    def test_syncs_month_tabs_ignores_others_and_stores_problems(self):
        self.write("Jan 2026", CSV_JAN)
        self.write("2026-02", "Day,Amount,Vendor\n3,10,X\n")
        self.write("Summary", "whatever\n")
        r = self.sync()
        self.assertEqual([(x.tab, x.status, x.entries) for x in r.results], [("Jan 2026", "synced", 3), ("2026-02", "synced", 1)])
        self.assertEqual(r.ignored_tabs, ["Summary"])
        self.assertTrue(r.ok)
        self.assertEqual([x["amount_cents"] for x in self.store.sheet_entries("Jan 2026")], [-1250, -450, -450])
        dup = [p for p in self.store.sheet_problems("Jan 2026") if "duplicate" in p["message"]]
        self.assertEqual(len(dup), 1)
        self.assertEqual(self.store.last_sync()["ok"], 1)

    def test_unchanged_tabs_are_skipped_changed_ones_reparsed_and_force_works(self):
        self.write("Jan 2026", CSV_JAN)
        self.sync()
        self.assertEqual([x.status for x in self.sync().results], ["unchanged"])
        self.assertEqual(self.sync().results[0].entries, 3)  # counts carried over
        self.write("Jan 2026", CSV_JAN + "7,1.00,Food,New,\n")
        self.assertEqual(self.sync().results[0].entries, 4)
        self.assertEqual([x.status for x in self.sync(force=True).results], ["synced"])

    def test_tab_without_header_is_reported_and_stored_as_error(self):
        self.write("Jan 2026", "a,b\n1,2\n")
        r = self.sync()
        self.assertFalse(r.ok)
        self.assertEqual(r.results[0].status, "error")
        self.assertIn("No header row", r.results[0].message)
        self.assertEqual(self.store.sheet_tab("Jan 2026")["errors"], 1)

    def test_year_less_tab_needs_default_year(self):
        self.write("March", "Day,Amount,Vendor\n3,1,X\n")
        self.assertEqual(self.sync().ignored_tabs, [])  # default_year=2026 makes "March" a month tab
        self.cfg = SheetConfig(source="csv", csv_dir=self.dir)
        self.assertEqual(self.sync().ignored_tabs, ["March"])

    def test_two_tabs_for_one_month_are_flagged(self):
        self.write("Jan 2026", CSV_JAN)
        self.write("January 2026", CSV_JAN)
        self.assertTrue(any("counted twice" in n for n in self.sync().notes))

    def test_tabs_that_vanish_from_the_source_are_reported_not_deleted(self):
        self.write("Jan 2026", CSV_JAN)
        self.sync()
        (self.dir / "Jan 2026.csv").unlink()
        self.write("Feb 2026", "Day,Amount,Vendor\n3,1,X\n")
        r = self.sync()
        self.assertEqual(r.missing_tabs, ["Jan 2026"])
        self.assertIsNotNone(self.store.sheet_tab("Jan 2026"))

    def test_source_failure_is_logged_and_leaves_stored_data_alone(self):
        self.write("Jan 2026", CSV_JAN)
        self.sync()
        broken = sh.GoogleSheetsSource(SID, session=FakeSession(code=403))
        with self.assertRaises(sh.SourceError):
            sh.sync_sheet(broken, self.store, self.cfg)
        self.assertEqual(self.store.last_sync()["ok"], 0)
        self.assertEqual(len(self.store.sheet_entries("Jan 2026")), 3)

    def test_google_source_end_to_end_through_sync(self):
        s = sh.GoogleSheetsSource(SID, session=FakeSession(
            tabs=[("Jan 2026", "GRID"), ("Notes", "GRID")],
            values={"Jan 2026": [["Day", "Amount", "Vendor"], ["5", "$1,200.00", "Landlord"]]}))
        r = sh.sync_sheet(s, self.store, self.cfg)
        self.assertEqual((r.results[0].entries, r.ignored_tabs), (1, ["Notes"]))
        self.assertEqual(self.store.sheet_entries("Jan 2026")[0]["amount_cents"], -120000)


FOLDER = "1FakeFolderIdForTestsOnly000000000"


class FakeDrive:
    """A tiny Drive + Sheets: folders hold files; spreadsheets hold tabs; tab values by (spreadsheet id, tab)."""

    def __init__(self, tree, sheets, values=None, page=2, fail=None):
        self.tree, self.sheets, self.values, self.page, self.fail, self.calls = tree, sheets, values or {}, page, fail, []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params))
        if self.fail:
            return FakeResp(*self.fail)
        if url == sh.DRIVE_API:
            parent = params["q"].split("'")[1]
            files = self.tree.get(parent, [])
            start = int(params.get("pageToken", 0))
            body = {"files": [dict(id=i, name=n, mimeType=m) for i, n, m in files[start:start + self.page]]}
            if start + self.page < len(files):
                body["nextPageToken"] = str(start + self.page)
            return FakeResp(200, body)
        sid = url.split("/spreadsheets/")[1].split("/")[0]
        if url.endswith("/values:batchGet"):
            names = [v.strip("'").replace("''", "'") for k, v in params if k == "ranges"]
            return FakeResp(200, {"valueRanges": [{"values": self.values.get((sid, n), [])} for n in names]})
        return FakeResp(200, {"sheets": [{"properties": {"title": t, "sheetType": ty}} for t, ty in self.sheets[sid]]})


def drive(**kw):
    F, S = sh.FOLDER_MIME, sh.SHEET_MIME
    tree = {FOLDER: [("y26", "2026", F), ("y27", "2027", F), ("notes", "Notes doc", "application/vnd.google-apps.document")],
            "y26": [("oct26", "October", S), ("sep26", "September", S), ("old", "archive", F)],
            "old": [("x", "Scratch", S)],
            "y27": [("oct27", "October", S), ("jan27", "January", S)]}
    sheets = {"oct26": [("Budget", "GRID"), ("Chart", "OBJECT")], "sep26": [("Budget", "GRID")], "x": [("Sheet1", "GRID")],
              "oct27": [("Budget", "GRID")], "jan27": [("Budget", "GRID")]}
    return FakeDrive(tree, sheets, **kw)


class TestDriveFolderSource(SyncBase):
    def test_lists_spreadsheets_in_year_folders_with_stable_names(self):
        src = sh.GoogleDriveFolderSource(FOLDER, session=drive())
        tabs = src.list_tabs()
        self.assertEqual(tabs, ["October - Budget", "Scratch - Sheet1", "September - Budget", "January - Budget",
                                "October 2027 - Budget"])  # 2026's names never change when 2027 arrives
        self.assertEqual([src.year_hint(t) for t in tabs], [2026, 2026, 2026, 2027, 2027])  # "archive" sits in 2026
        self.assertEqual(src.year_hint("nope"), None)

    def test_reads_tab_values_per_spreadsheet(self):
        d = drive(values={("oct27", "Budget"): [["Day", "Amount", "Vendor"], ["5", "9.00", "Cafe"]],
                          ("oct26", "Budget"): [["Day", "Amount", "Vendor"], [5, 12.5, "Deli"]]})
        src = sh.GoogleDriveFolderSource(FOLDER, session=d)
        out = src.read_tabs(["October - Budget", "October 2027 - Budget"])  # lists first if needed
        self.assertEqual(out["October - Budget"][1], ["5", "12.5", "Deli"])
        self.assertEqual(out["October 2027 - Budget"][1][2], "Cafe")

    def test_sync_uses_the_folder_year(self):
        d = drive(values={("jan27", "Budget"): [["Day", "Amount", "Vendor"], ["3", "4.00", "Bakery"]]})
        r = sh.sync_sheet(sh.GoogleDriveFolderSource(FOLDER, session=d), self.store, self.cfg)
        jan = [x for x in r.results if x.tab == "January - Budget"]
        self.assertEqual(self.store.sheet_tab("January - Budget")["year"], 2027)  # default_year is ignored here
        self.assertEqual(jan[0].entries, 1)

    def test_api_not_enabled_and_access_errors_are_actionable(self):
        body = {"error": {"message": "Google Drive API has not been used in project 1 before or it is disabled.",
                          "details": [{"reason": "SERVICE_DISABLED"}]}}
        with self.assertRaisesRegex(sh.SourceError, "The Google Drive API isn't enabled"):
            sh.GoogleDriveFolderSource(FOLDER, session=drive(fail=(403, body))).list_tabs()
        with self.assertRaisesRegex(sh.SourceError, "Share the folder with"):
            sh.GoogleDriveFolderSource(FOLDER, session=drive(fail=(403, {"error": {"message": "nope"}}))).list_tabs()
        with self.assertRaisesRegex(sh.SourceError, "Check folder in config.toml"):
            sh.GoogleDriveFolderSource(FOLDER, session=drive(fail=(404, {}))).list_tabs()

    def test_scope_is_read_only(self):
        self.assertTrue(sh.DRIVE_SCOPE.endswith("drive.readonly"))

    def test_config(self):
        c = parse_sheet_config({"source": "google", "folder": f"https://drive.google.com/drive/u/0/folders/{FOLDER}",
                                "credentials_file": "~/k.json"})
        self.assertEqual((c.folder_id, c.spreadsheet_id), (FOLDER, None))
        self.assertIsInstance(sh.build_source(c), sh.GoogleDriveFolderSource)
        for bad in ({"source": "google", "credentials_file": "~/k.json"},
                    {"source": "google", "folder": FOLDER, "spreadsheet_id": SID, "credentials_file": "~/k.json"},
                    {"source": "google", "folder": "x", "credentials_file": "~/k.json"}):
            with self.assertRaises(ConfigError):
                parse_sheet_config(bad)


if __name__ == "__main__":
    unittest.main()


class TestExcelInDrive(SyncBase):
    """Excel files kept in a Drive folder are downloaded (read-only) and read with openpyxl."""

    @staticmethod
    def workbook_bytes():
        import io
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Budget"
        acct = '_($* #,##0.00_);_($* (#,##0.00);_($* "-"??_);_(@_)'
        ws.append(["Date", "Cost", "Merchant", "Category", "Payment"])
        ws.append(["Monthly", 412.36, "Evergreen Auto", "Car", None])
        ws.append([7, 0, "Employer", "Salary", 3250.00])
        ws.append([9, 12.3399999, "Cafe", "Food", None])
        ws.append(["NOTES", "Pulled $500 from savings", None, None, None])
        for row in ws.iter_rows(min_row=2, min_col=2, max_col=2):
            row[0].number_format = acct
        ws.append([])
        wb.create_sheet("Chart data")
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    def test_excel_workbooks_in_year_folders(self):
        F, X = sh.FOLDER_MIME, sh.XLSX_MIME
        d = FakeDrive({FOLDER: [("y", "2026", F)], "y": [("julx", "July.xlsx", X), ("tpl", "Template.xlsx", X)]},
                      sheets={})
        data = self.workbook_bytes()
        real_get = d.get

        def get(url, params=None, timeout=None):
            if params and params.get("alt") == "media":
                d.calls.append((url, params))
                r = FakeResp(200, {})
                r.content = data
                return r
            return real_get(url, params, timeout)
        d.get = get
        src = sh.GoogleDriveFolderSource(FOLDER, session=d)
        self.assertEqual(src.list_tabs(), ["July - Budget", "July - Chart data", "Template - Budget", "Template - Chart data"])
        rows = src.read_tabs(["July - Budget"])["July - Budget"]
        self.assertEqual(rows[1], ["Monthly", "412.36", "Evergreen Auto", "Car"])
        self.assertEqual(rows[2], ["7", "-", "Employer", "Salary", "3250"])  # the accounting zero shows as "-"
        self.assertEqual(rows[3][:2], ["9", "12.34"])
        self.assertEqual(len(rows), 5)  # trailing empty row dropped
        downloads = [c for c in d.calls if c[1] and c[1].get("alt") == "media"]
        self.assertEqual(len(downloads), 2)  # each workbook downloaded once, then reused
        r = sh.sync_sheet(src, self.store, self.cfg)
        july = [x for x in r.results if x.tab == "July - Budget"][0]
        self.assertEqual((july.entries, july.errors), (3, 0))
        self.assertIn("Template - Budget", r.ignored_tabs)
        amounts = sorted(e["amount_cents"] for e in self.store.sheet_entries("July - Budget"))
        self.assertEqual(amounts, [-41236, -1234, 325000])
