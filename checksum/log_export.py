"""Copy the spending log kept in Checksum into your Google Sheets: a tab named "Checksum" in each month's Sheet (in the
year folders of the [sheet] folder), in the spreadsheet's own columns. The tab is rewritten after every change; it's a
copy for reading on the go and a failsafe, never read back (the sync skips it), so its rows aren't counted twice.

This is the only place Checksum writes to Google, and only to that one tab: everything else stays read-only. Google
doesn't let a service account create files in a personal Drive, so the month's Sheet must exist (you create it);
Excel files in Drive can't be written either."""
from __future__ import annotations

import json
from datetime import date, datetime

from .config import SheetConfig
from .sheetparse import parse_tab_name
from .sheets import API, DRIVE_SCOPE, SHEET_MIME, GoogleDriveFolderSource, SourceError, google_session, service_account_email
from .store import Store

TAB = "Checksum"
WRITE_SCOPE = "https://www.googleapis.com/auth/spreadsheets"
HEADER = ["Date", "Cost", "Merchant", "Category", "Payment", "Notes"]


def is_export_tab(tab: str) -> bool:
    """A tab name as the sync sees it ("December - Checksum") that is Checksum's own copy."""
    return tab == TAB or tab.endswith(" - " + TAB)


def month_rows(entries, cfg: SheetConfig, now: datetime | None = None) -> list[list]:
    """The tab's cells: your spreadsheet's columns (spending as you type it, money in under Payment), then totals."""
    rows, spent, received = [HEADER], 0, 0
    for e in entries:
        c = e["amount_cents"]
        spent += -c if c < 0 else 0
        received += c if c > 0 else 0
        day = int(e["entry_date"][8:]) if e["day_known"] else "Monthly"
        if cfg.spending_sign == "negative":
            cost, payment = c / 100, ""
        else:
            cost, payment = (-c / 100, "") if c < 0 else ("", c / 100)
        rows.append([day, cost, e["vendor"], e["category"] or "", payment, e["notes"] or ""])
    when = (now or datetime.now()).strftime("%Y-%m-%d %H:%M")
    rows += [[], ["Total spent:", spent / 100], ["Total received:", received / 100], [],
             [f"Copied from Checksum {when}. Add or change entries in Checksum (or in your own tab): this tab is "
              "rewritten after every change, and Checksum doesn't read it."]]
    return rows


def months_to_write(store: Store) -> list[str]:
    """From the month you started logging in Checksum to the latest entry (or this month): months with no entries
    left are written too, so a deleted entry disappears from the copy."""
    started = store.setting("log_started")
    if not started:
        return []
    last = max([r["entry_date"][:7] for r in store.log_entries()] + [date.today().strftime("%Y-%m")])
    y, m = map(int, started[:7].split("-"))
    out = []
    while f"{y}-{m:02d}" <= last:
        out.append(f"{y}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


class Exporter:
    def __init__(self, cfg: SheetConfig, session=None):
        if cfg.source != "google" or not cfg.folder_id:
            raise SourceError("Copying to Google Sheets needs source = \"google\" with a folder of monthly Sheets.")
        self.cfg = cfg
        self.session = session or google_session(cfg.credentials_file, [DRIVE_SCOPE, WRITE_SCOPE])

    def sheets_by_month(self) -> dict[str, tuple[str, str, str]]:
        """'YYYY-MM' -> (file id, title, mime type) for the month spreadsheets under the folder."""
        src = GoogleDriveFolderSource(self.cfg.folder_id, self.cfg.credentials_file, session=self.session)
        out = {}
        for sid, title, year, mime in src._spreadsheets():
            ym = parse_tab_name(title, year or self.cfg.default_year)
            if ym:
                out.setdefault(f"{ym[0]}-{ym[1]:02d}", (sid, title, mime))
        return out

    def _send(self, method: str, url: str, **kw) -> dict:
        try:
            resp = self.session.request(method, url, timeout=30, **kw)
        except Exception as e:  # network down, DNS, TLS...
            raise SourceError(f"Could not reach Google ({type(e).__name__}). Check your internet connection.")
        if resp.status_code == 200:
            return resp.json()
        who = service_account_email(self.cfg.credentials_file) if self.cfg.credentials_file else None
        if resp.status_code == 403:
            raise SourceError("Google refused to write. Share the folder with " + (who or "the service account's email")
                              + " as an Editor (Viewer only lets Checksum read).")
        raise SourceError(f"Google Sheets API returned HTTP {resp.status_code}. Try again later.")

    def write(self, sid: str, rows: list[list]) -> None:
        meta = self._send("GET", f"{API}/{sid}", params={"fields": "sheets.properties(sheetId,title)"})
        tabs = {s["properties"]["title"]: s["properties"].get("sheetId") for s in meta.get("sheets", [])}
        if TAB not in tabs:
            self._send("POST", f"{API}/{sid}:batchUpdate", json={"requests": [{"addSheet": {"properties": {"title": TAB}}}]})
        self.drop_blank_default(sid, tabs)
        self._send("POST", f"{API}/{sid}/values/{TAB}!A1:Z1000:clear", json={})
        self._send("PUT", f"{API}/{sid}/values/{TAB}!A1", params={"valueInputOption": "RAW"}, json={"values": rows})


    def drop_blank_default(self, sid: str, tabs: dict) -> None:
        """A new Google Sheet comes with an empty "Sheet1": remove it once the Checksum tab is there, so the month's
        Sheet is just the copy. Only when it's completely empty: a tab with anything typed in it is kept."""
        if "Sheet1" not in tabs:
            return
        values = self._send("GET", f"{API}/{sid}/values/Sheet1!A1:Z1000").get("values", [])
        if any(cell not in ("", None) for row in values for cell in row):
            return
        self._send("POST", f"{API}/{sid}:batchUpdate", json={"requests": [{"deleteSheet": {"sheetId": tabs["Sheet1"]}}]})


def export(store: Store, cfg: SheetConfig, session=None) -> dict:
    """Write every month since logging started; returns (and stores, as the setting log_export) what happened."""
    status = dict(when=datetime.now().isoformat(timespec="seconds"), written=[], missing=[], excel=[], error=None)
    try:
        ex = Exporter(cfg, session)
        sheets = ex.sheets_by_month()
        for ym in months_to_write(store):
            entries = store.log_entries(ym)
            target = sheets.get(ym)
            if target is None:
                if entries:
                    status["missing"].append(ym)
                continue
            sid, title, mime = target
            if mime != SHEET_MIME:
                if entries:
                    status["excel"].append(title)
                continue
            ex.write(sid, month_rows(entries, cfg))
            status["written"].append(title)
    except SourceError as e:
        status["error"] = str(e)
    store.set_setting("log_export", json.dumps(status))
    return status


def last_status(store: Store) -> dict | None:
    try:
        return json.loads(store.setting("log_export") or "null")
    except ValueError:
        return None
