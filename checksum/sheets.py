"""Spending-log sources (Google Sheets, CSV folder) and the sync that feeds the store.

Google access is read-only (spreadsheets.readonly scope) through a service account that you share the sheet with as
Viewer. The key file's *path* lives in config.toml; this module refuses key files that sit inside a git repository and
warns about files other users can read. Cells are fetched as FORMATTED values, i.e. exactly what you see on screen.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import stat
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote

from .config import SheetConfig
from .sheetparse import parse_tab, parse_tab_name
from .store import Store

SCOPE = "https://www.googleapis.com/auth/spreadsheets.readonly"
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.readonly"  # only to list a folder's spreadsheets; never writes
API = "https://sheets.googleapis.com/v4/spreadsheets"
DRIVE_API = "https://www.googleapis.com/drive/v3/files"
FOLDER_MIME = "application/vnd.google-apps.folder"
SHEET_MIME = "application/vnd.google-apps.spreadsheet"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"  # Excel files kept in Drive
MAX_XLSX_BYTES = 15 * 1024 * 1024
MAX_SPREADSHEETS = 300  # a folder holding more than this is probably not the spending log
BATCH = 15  # tabs per batchGet request
MAX_CSV_BYTES = 10 * 1024 * 1024


class SourceError(Exception):
    """The source could not be read. The message is safe to show the user."""


class SheetSource:
    name = "source"

    def list_tabs(self) -> list[str]:
        raise NotImplementedError

    def read_tabs(self, tabs: list[str]) -> dict[str, list[list[str]]]:
        raise NotImplementedError

    def year_hint(self, tab: str) -> int | None:
        """The year a tab belongs to when the source knows it (e.g. from a "2026" folder)."""
        return None


# ---------- CSV folder ----------

class CsvFolderSource(SheetSource):
    def __init__(self, folder: Path):
        self.folder = Path(folder).expanduser()
        self.name = f"csv:{self.folder}"

    def list_tabs(self) -> list[str]:
        if not self.folder.is_dir():
            raise SourceError(f"CSV folder {self.folder} does not exist.")
        return sorted(self._files())

    def _files(self) -> dict[str, Path]:
        """Tab name -> file. Any case of ".csv": Linux file names are case-sensitive, so "July.CSV" must count too."""
        return {p.stem: p for p in self.folder.iterdir() if p.suffix.lower() == ".csv" and p.is_file()}

    def read_tabs(self, tabs: list[str]) -> dict[str, list[list[str]]]:
        out = {}
        files = self._files()
        for t in tabs:
            p = files.get(t) or self.folder / f"{t}.csv"
            if p.stat().st_size > MAX_CSV_BYTES:
                raise SourceError(f"{p.name} is larger than {MAX_CSV_BYTES // 1024 // 1024} MB; is it really a spending log?")
            with open(p, newline="", encoding="utf-8-sig", errors="replace") as f:
                out[t] = [list(r) for r in csv.reader(f)]
        return out


# ---------- Google Sheets ----------

def service_account_email(credentials_file: Path) -> str | None:
    try:
        return json.loads(Path(credentials_file).read_text()).get("client_email")
    except (OSError, ValueError):
        return None


def check_key_file(path: Path) -> list[str]:
    """Raise SourceError for unusable key files; return warnings for risky ones."""
    path = Path(path).expanduser()
    if not path.is_file():
        raise SourceError(f"Service-account key file not found: {path}")
    for parent in path.resolve().parents:
        if (parent / ".git").exists():
            raise SourceError(f"{path} is inside a git repository ({parent}). Move the key file somewhere outside "
                              "any repo so it can never be committed.")
    warns = []
    if os.name != "nt" and stat.S_IMODE(path.stat().st_mode) & 0o077:
        warns.append(f"{path} is readable by other users. Run: chmod 600 {path}")
    return warns


def google_session(credentials_file: Path, scopes: list[str] | None = None):
    check_key_file(credentials_file)
    try:
        from google.auth.transport.requests import AuthorizedSession
        from google.oauth2 import service_account
    except ImportError:
        raise SourceError("Google support isn't installed. Run: pip install -e \".[sheets]\"")
    try:
        creds = service_account.Credentials.from_service_account_file(str(Path(credentials_file).expanduser()),
                                                                      scopes=scopes or [SCOPE])
    except (ValueError, OSError) as e:
        raise SourceError(f"The key file couldn't be read as a service-account key ({type(e).__name__}).")
    return AuthorizedSession(creds)


class GoogleSheetsSource(SheetSource):
    def __init__(self, spreadsheet_id: str, credentials_file: Path | None = None, session=None):
        self.spreadsheet_id = spreadsheet_id
        self.credentials_file = Path(credentials_file).expanduser() if credentials_file else None
        self._session = session
        self.name = f"google:{spreadsheet_id[:6]}..."

    @property
    def session(self):
        if self._session is None:
            if not self.credentials_file:
                raise SourceError("No credentials file configured.")
            self._session = google_session(self.credentials_file)
        return self._session

    def _get(self, url: str, params) -> dict:
        return google_get(self.session, url, params, self.credentials_file)

    def list_tabs(self) -> list[str]:
        data = self._get(f"{API}/{self.spreadsheet_id}", {"fields": "sheets.properties(title,sheetType)"})
        return [s["properties"]["title"] for s in data.get("sheets", [])
                if s["properties"].get("sheetType", "GRID") == "GRID"]

    def read_tabs(self, tabs: list[str]) -> dict[str, list[list[str]]]:
        out: dict[str, list[list[str]]] = {}
        for i in range(0, len(tabs), BATCH):
            chunk = tabs[i:i + BATCH]
            params = [("ranges", "'" + t.replace("'", "''") + "'") for t in chunk] + [
                ("valueRenderOption", "FORMATTED_VALUE"), ("majorDimension", "ROWS")]
            data = self._get(f"{API}/{self.spreadsheet_id}/values:batchGet", params)
            ranges = data.get("valueRanges", [])
            if len(ranges) != len(chunk):
                raise SourceError("Google returned an unexpected number of tabs; try again.")
            for t, vr in zip(chunk, ranges):
                out[t] = [[str(c) for c in row] for row in vr.get("values", [])]
        return out


def google_get(session, url: str, params, credentials_file: Path | None) -> dict:
    """GET a Google API; failures become short, actionable messages (Google's response bodies are never shown)."""
    return google_fetch(session, url, params, credentials_file).json()


def google_fetch(session, url: str, params, credentials_file: Path | None):
    try:
        resp = session.get(url, params=params, timeout=30)
    except SourceError:
        raise
    except Exception as e:  # network down, DNS, TLS...
        raise SourceError(f"Could not reach Google ({type(e).__name__}). Check your internet connection.")
    code = resp.status_code
    if code == 200:
        return resp
    api = "Google Drive API" if url.startswith(DRIVE_API) else "Google Sheets API"
    try:
        detail = resp.json().get("error", {})
        disabled = any(d.get("reason") == "SERVICE_DISABLED" for d in detail.get("details", []) if isinstance(d, dict)) \
            or "has not been used" in str(detail.get("message", ""))
    except Exception:
        disabled = False
    if code == 403 and disabled:
        raise SourceError(f"The {api} isn't enabled for your Google Cloud project. Enable it in the Cloud Console "
                          "(APIs & Services > Library), wait a few minutes, and try again.")
    who = service_account_email(credentials_file) if credentials_file else None
    what = "folder" if url.startswith(DRIVE_API) else "spreadsheet"
    hints = {
        401: "Google rejected the credentials. Re-download the service-account key and check the system clock.",
        403: f"Access denied. Share the {what} with " + (f"{who}" if who else "the service account's email")
             + f" as a Viewer, and make sure the {api} is enabled for the project.",
        404: f"{what.capitalize()} not found. Check {'folder' if what == 'folder' else 'spreadsheet_id'} in "
             "config.toml, and that it's shared with " + (f"{who}." if who else "the service account."),
        429: "Google rate limit hit. Wait a minute and try again.",
    }
    raise SourceError(f"{api} returned HTTP {code}. " + hints.get(code, "Try again later."))


_ACCOUNTING_ZERO = re.compile(r'"-"|_\(|\* ')  # accounting formats show 0 as "-"


def excel_cell_text(cell) -> str:
    """A cell as the sheet shows it, close enough for the parser: amounts to cents, an accounting-format zero as "-"
    (it means "nothing here", and must not count as a $0.00 cost), dates as month/day/year, day numbers as integers."""
    v = cell.value
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (datetime, date)):
        return f"{v.month}/{v.day}/{v.year}"
    if isinstance(v, (int, float)):
        if v == 0 and _ACCOUNTING_ZERO.search(getattr(cell, "number_format", "") or ""):
            return "-"
        if float(v).is_integer():
            return str(int(v))
        return f"{round(float(v), 2):.2f}"
    return str(v).strip()


class GoogleDriveFolderSource(SheetSource):
    """Every spreadsheet in a Drive folder and its sub-folders (e.g. one folder per year, one spreadsheet per month).
    Tabs are named like Google's CSV downloads, "<spreadsheet> - <tab>"; the year comes from the nearest folder named
    like a year. If two spreadsheets in different years share a name, the later ones get the year added."""

    def __init__(self, folder_id: str, credentials_file: Path | None = None, session=None, max_depth: int = 3):
        self._books: dict[str, object] = {}  # downloaded Excel workbooks, once per sync
        self.folder_id = folder_id
        self.credentials_file = Path(credentials_file).expanduser() if credentials_file else None
        self._session = session
        self.max_depth = max_depth
        self.name = f"google-folder:{folder_id[:6]}..."
        self._tabs: dict[str, tuple[str, str, int | None, str]] = {}  # name -> (file id, tab title, year, mime type)

    @property
    def session(self):
        if self._session is None:
            if not self.credentials_file:
                raise SourceError("No credentials file configured.")
            self._session = google_session(self.credentials_file, [DRIVE_SCOPE, SCOPE])
        return self._session

    def _get(self, url, params):
        return google_get(self.session, url, params, self.credentials_file)

    def _children(self, folder_id: str) -> list[dict]:
        out, token = [], None
        while True:
            params = {"q": f"'{folder_id}' in parents and trashed = false", "fields": "nextPageToken, files(id, name, mimeType)",
                      "pageSize": 200, "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
            if token:
                params["pageToken"] = token
            data = self._get(DRIVE_API, params)
            out += data.get("files", [])
            token = data.get("nextPageToken")
            if not token:
                return out

    def _spreadsheets(self) -> list[tuple[str, str, int | None, str]]:
        """(id, title, year, mime type) for every spreadsheet (Google Sheets or Excel file) under the folder."""
        found, stack = [], [(self.folder_id, [], 0)]
        while stack:
            fid, path, depth = stack.pop()
            for f in self._children(fid):
                if f.get("mimeType") == FOLDER_MIME and depth < self.max_depth:
                    stack.append((f["id"], path + [f.get("name", "")], depth + 1))
                elif f.get("mimeType") in (SHEET_MIME, XLSX_MIME):
                    year = next((int(p) for p in reversed(path) if re.fullmatch(r"(19|20)\d\d", p.strip())), None)
                    title = re.sub(r"\.xlsx$", "", f.get("name", "").strip(), flags=re.I)  # "July.xlsx" -> "July"
                    found.append((f["id"], title, year, f["mimeType"]))
                    if len(found) > MAX_SPREADSHEETS:
                        raise SourceError(f"The folder holds more than {MAX_SPREADSHEETS} spreadsheets; is it the right one?")
        return sorted(found, key=lambda x: (x[2] or 0, x[1], x[0]))

    def _workbook(self, file_id: str):
        """Download an Excel file from Drive (read-only) and open it; values as last calculated and saved."""
        if file_id not in self._books:
            try:
                import openpyxl
            except ImportError:
                raise SourceError("Reading Excel files needs openpyxl. Run: pip install -e \".[sheets]\"")
            resp = google_fetch(self.session, f"{DRIVE_API}/{file_id}", {"alt": "media", "supportsAllDrives": "true"},
                                self.credentials_file)
            data = resp.content
            if len(data) > MAX_XLSX_BYTES:
                raise SourceError(f"A workbook is larger than {MAX_XLSX_BYTES // 1024 // 1024} MB; is it really a spending log?")
            try:
                self._books[file_id] = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            except Exception as e:  # not really an Excel file, or damaged
                raise SourceError(f"An Excel file in the folder couldn't be read ({type(e).__name__}).")
        return self._books[file_id]

    def _tab_titles(self, sid: str, mime: str) -> list[str]:
        if mime == XLSX_MIME:
            return [ws.title for ws in self._workbook(sid).worksheets]
        data = self._get(f"{API}/{sid}", {"fields": "sheets.properties(title,sheetType)"})
        return [s.get("properties", {}).get("title", "") for s in data.get("sheets", [])
                if s.get("properties", {}).get("sheetType", "GRID") == "GRID"]

    def list_tabs(self) -> list[str]:
        self._tabs = {}
        for sid, title, year, mime in self._spreadsheets():
            for tab in self._tab_titles(sid, mime):
                name = f"{title} - {tab}"
                if name in self._tabs:  # same spreadsheet name in another year: keep the earlier name stable
                    name = f"{title} {year} - {tab}" if year and str(year) not in title else f"{title} ({sid[:6]}) - {tab}"
                self._tabs[name] = (sid, tab, year, mime)
        return list(self._tabs)

    def year_hint(self, tab: str) -> int | None:
        return self._tabs.get(tab, (None, None, None, None))[2]

    def read_tabs(self, tabs: list[str]) -> dict[str, list[list[str]]]:
        if any(t not in self._tabs for t in tabs):
            self.list_tabs()
        by_sheet: dict[str, list[str]] = {}
        for t in tabs:
            by_sheet.setdefault(self._tabs[t][0], []).append(t)
        out: dict[str, list[list[str]]] = {}
        for sid, names in by_sheet.items():
            if self._tabs[names[0]][3] == XLSX_MIME:
                book = self._workbook(sid)
                for n in names:
                    rows = [[excel_cell_text(c) for c in row] for row in book[self._tabs[n][1]].iter_rows()]
                    while rows and not any(rows[-1]):
                        rows.pop()
                    out[n] = [r[:max((i + 1 for i, c in enumerate(r) if c), default=0)] for r in rows]
                continue
            for i in range(0, len(names), BATCH):
                chunk = names[i:i + BATCH]
                params = [("ranges", "'" + self._tabs[n][1].replace("'", "''") + "'") for n in chunk] + [
                    ("valueRenderOption", "FORMATTED_VALUE"), ("majorDimension", "ROWS")]
                ranges = self._get(f"{API}/{sid}/values:batchGet", params).get("valueRanges", [])
                if len(ranges) != len(chunk):
                    raise SourceError("Google returned an unexpected number of tabs; try again.")
                for n, vr in zip(chunk, ranges):
                    out[n] = [[str(c) for c in row] for row in vr.get("values", [])]
        return out


def build_source(cfg: SheetConfig) -> SheetSource:
    if cfg.source == "google" and cfg.folder_id:
        return GoogleDriveFolderSource(cfg.folder_id, cfg.credentials_file)
    if cfg.source == "google":
        return GoogleSheetsSource(cfg.spreadsheet_id, cfg.credentials_file)
    return CsvFolderSource(cfg.csv_dir)


# ---------- sync ----------

@dataclass
class TabResult:
    tab: str
    status: str  # synced | unchanged | error
    entries: int = 0
    errors: int = 0
    warnings: int = 0
    message: str = ""


@dataclass
class SyncReport:
    source: str
    results: list[TabResult] = field(default_factory=list)
    ignored_tabs: list[str] = field(default_factory=list)  # not month-like (Summary, Template...)
    missing_tabs: list[str] = field(default_factory=list)  # stored earlier, gone from the source
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(r.status != "error" for r in self.results)


def _content_hash(rows: list[list[str]]) -> str:
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()


def sync_sheet(source: SheetSource, store: Store, cfg: SheetConfig, *, force: bool = False) -> SyncReport:
    report = SyncReport(source.name)
    try:
        tabs = source.list_tabs()
        month_tabs: dict[str, tuple[int, int]] = {}
        for t in tabs:
            if t == "Checksum" or t.endswith(" - Checksum"):  # Checksum's own copy of its log (log_export): never read
                continue
            ym = parse_tab_name(t, source.year_hint(t) or cfg.default_year)
            if ym:
                month_tabs[t] = ym
            else:
                report.ignored_tabs.append(t)
        by_month: dict[tuple[int, int], list[str]] = {}
        for t, ym in month_tabs.items():
            by_month.setdefault(ym, []).append(t)
        for ym, names in by_month.items():
            if len(names) > 1:
                report.notes.append(f"Tabs {', '.join(map(repr, names))} all cover {ym[0]}-{ym[1]:02d}; "
                                    "entries may be counted twice.")
        report.missing_tabs = sorted(r["tab"] for r in store.sheet_tabs() if r["tab"] not in month_tabs)
        content = source.read_tabs(list(month_tabs))
    except SourceError as e:
        store.record_sync(source.name, False, {"error": str(e)})
        raise

    for tab, (year, month) in sorted(month_tabs.items(), key=lambda kv: (kv[1], kv[0])):
        rows = content[tab]
        h = _content_hash(rows)
        if not force and store.tab_content_hash(tab) == h:
            row = store.sheet_tab(tab)
            report.results.append(TabResult(tab, "unchanged", row["entries"], row["errors"], row["warnings"]))
            continue
        parsed = parse_tab(rows, year, month, columns=cfg.columns, spending_sign=cfg.spending_sign,
                           income_categories=cfg.income_categories)
        store.replace_sheet_tab(tab, year, month, parsed.rows_read, parsed.entries, parsed.problems, h)
        errors = sum(p.severity == "error" for p in parsed.problems)
        tab_level = next((p.message for p in parsed.problems if p.row_number == 0), "")
        report.results.append(TabResult(tab, "error" if tab_level else "synced", len(parsed.entries), errors,
                                        len(parsed.problems) - errors, tab_level))
    store.record_sync(source.name, report.ok, {
        "tabs": len(report.results), "entries": sum(r.entries for r in report.results),
        "errors": sum(r.errors for r in report.results), "ignored_tabs": len(report.ignored_tabs)})
    return report
