"""Spending-log sources (Google Sheets, CSV folder) and the sync that feeds the store.

Google access is read-only (spreadsheets.readonly scope) through a service account that you share the sheet with as
Viewer. The key file's *path* lives in config.toml; this module refuses key files that sit inside a git repository and
warns about files other users can read. Cells are fetched as FORMATTED values, i.e. exactly what you see on screen.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import stat
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

from .config import SheetConfig
from .sheetparse import parse_tab, parse_tab_name
from .store import Store

SCOPE = "https://www.googleapis.com/auth/spreadsheets.readonly"
API = "https://sheets.googleapis.com/v4/spreadsheets"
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


# ---------- CSV folder ----------

class CsvFolderSource(SheetSource):
    def __init__(self, folder: Path):
        self.folder = Path(folder).expanduser()
        self.name = f"csv:{self.folder}"

    def list_tabs(self) -> list[str]:
        if not self.folder.is_dir():
            raise SourceError(f"CSV folder {self.folder} does not exist.")
        return sorted(p.stem for p in self.folder.glob("*.csv") if p.is_file())

    def read_tabs(self, tabs: list[str]) -> dict[str, list[list[str]]]:
        out = {}
        for t in tabs:
            p = self.folder / f"{t}.csv"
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


def google_session(credentials_file: Path):
    check_key_file(credentials_file)
    try:
        from google.auth.transport.requests import AuthorizedSession
        from google.oauth2 import service_account
    except ImportError:
        raise SourceError("Google support isn't installed. Run: pip install -e \".[sheets]\"")
    try:
        creds = service_account.Credentials.from_service_account_file(str(Path(credentials_file).expanduser()), scopes=[SCOPE])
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
        try:
            resp = self.session.get(url, params=params, timeout=30)
        except SourceError:
            raise
        except Exception as e:  # network down, DNS, TLS...
            raise SourceError(f"Could not reach Google Sheets ({type(e).__name__}). Check your internet connection.")
        code = resp.status_code
        if code == 200:
            return resp.json()
        who = service_account_email(self.credentials_file) if self.credentials_file else None
        hints = {
            401: "Google rejected the credentials. Re-download the service-account key and check the system clock.",
            403: "Access denied. Share the spreadsheet with " + (f"{who}" if who else "the service account's email")
                 + " as a Viewer, and make sure the Google Sheets API is enabled for the project.",
            404: "Spreadsheet not found. Check spreadsheet_id in config.toml.",
            429: "Google rate limit hit. Wait a minute and try again.",
        }
        raise SourceError(f"Google Sheets returned HTTP {code}. " + hints.get(code, "Try again later."))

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


def build_source(cfg: SheetConfig) -> SheetSource:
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
            ym = parse_tab_name(t, cfg.default_year)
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
