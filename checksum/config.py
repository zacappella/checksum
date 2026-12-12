"""config.toml (in the private data directory, never in the repo). Holds settings and *paths* to secrets, not secrets."""
from __future__ import annotations

import json
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .paths import config_path, ensure_private_dir
from .sheetparse import ALIASES, SIGNS

TEMPLATE = '''# Checksum configuration. Lives outside the repo; keep it private.

[sheet]
# Where your monthly spending-log tabs come from: "google" (read-only, via a service account) or "csv"
# (a folder of CSV exports, one file per month, named like "2026-01.csv" or "Jan 2026.csv").
source = "csv"

# --- source = "csv" ---
# csv_dir = "~/Documents/spending-log-csv"

# --- source = "google" ---
# Paste the spreadsheet's URL or just its ID.
# Either one spreadsheet with a tab per month:
# spreadsheet_id = "https://docs.google.com/spreadsheets/d/XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX/edit"
# or a Drive folder of spreadsheets (sub-folders named by year are read too; the year comes from the folder):
# folder = "https://drive.google.com/drive/folders/XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX"
# Path to the service-account key file (a secret: keep it OUTSIDE the repo, readable only by you).
# credentials_file = "~/.config/checksum/service-account.json"

# Tabs named only with a month ("March") are assumed to be in this year.
# default_year = 2026

# Money convention in YOUR sheet. "positive": you type spending as positive numbers (12.50 means you spent $12.50).
# "negative": spending is typed as negative numbers.
spending_sign = "positive"
# Rows in these categories are money coming IN (only matters when spending_sign = "positive").
income_categories = ["Income", "Paycheck"]

# Copy the spending log you keep in Checksum into your Google Sheets (source = "google" with a folder only): a tab
# named "Checksum" in each month's Sheet, rewritten after every change and never read back. Needs the folder shared
# with the service account as an Editor; Checksum doesn't create the month's Sheet, only its own tab in it.
# write_log = true

# Only needed when your header names aren't the usual ones (Date/Day, Amount, Vendor/Merchant, Category, Notes).
# [sheet.columns]
# date = "Day"
# amount = "Amount"
# vendor = "Vendor"
# category = "Category"
# notes = "Notes"
# income = "Payment"   # a second amount column for money coming in, if your sheet has one

[reconcile]
# Bank/card transactions that aren't expected in the spending log, by description (case-insensitive regexes).
# Money moving between two imported accounts is recognized on its own; these catch the rest.
# transfer_patterns = ["\\btransfer (?:to|from) share\\b", "\\bpayment thank you\\b", "\\bcrd epay\\b",
#                      "\\binternet transfer from account\\b", "\\bautopay\\b"]
# ignore_patterns = ["^dividend deposit\\b"]

[categories]
# Categories for statement transactions nothing else categorized, by description (case-insensitive regexes). They're
# tried before the built-in rules (restaurants, gas stations, insurers...). The category can be one of yours.
# [categories.rules]
# "Pet Care" = "kibble barn|happy paws"
# "Not spending" = "venmo cashout"

[statements]
# Where you save statement PDFs: the default folder for "Import a folder" in the web UI.
# folder = "~/Documents/Bank Statements/2026"

[backup]
# A folder off this laptop for password-encrypted backups, e.g. the "My Drive" folder Google Drive for desktop
# keeps in sync. Set it with `checksum backup --offsite FOLDER`, and the passphrase with
# `checksum backup --set-passphrase`. Local copies are always kept in the data folder's backups/.
# offsite = "~/Library/CloudStorage/GoogleDrive-you@example.com/My Drive/Checksum backups"
'''

SHEET_ID_RE = re.compile(r"[A-Za-z0-9_-]{20,}")


class ConfigError(Exception):
    pass


class NoSpendingLog(ConfigError):
    """No spending log is set up (no config.toml, or no [sheet] section). That's allowed: the log is optional."""


@dataclass(frozen=True)
class SheetConfig:
    source: str = "csv"
    spreadsheet_id: str | None = None
    folder_id: str | None = None  # a Drive folder of spreadsheets (e.g. year folders of monthly spreadsheets)
    credentials_file: Path | None = None
    csv_dir: Path | None = None
    default_year: int | None = None
    columns: dict = field(default_factory=dict)
    spending_sign: str = "positive"
    income_categories: tuple[str, ...] = ()
    write_log: bool = False  # copy the spending log kept in Checksum into a "Checksum" tab of each month's Google Sheet


def extract_spreadsheet_id(value: str) -> str:
    m = re.search(r"/spreadsheets/d/([A-Za-z0-9_-]+)", value)
    candidate = m.group(1) if m else value.strip()
    if not SHEET_ID_RE.fullmatch(candidate):
        raise ConfigError("spreadsheet_id doesn't look like a Google spreadsheet ID or URL.")
    return candidate


def extract_folder_id(value: str) -> str:
    m = re.search(r"/folders/([A-Za-z0-9_-]+)", value)
    candidate = m.group(1) if m else value.strip()
    if not SHEET_ID_RE.fullmatch(candidate):
        raise ConfigError("folder doesn't look like a Google Drive folder ID or URL.")
    return candidate


def _path(value, key: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{key} must be a path string.")
    return Path(value).expanduser()


def parse_sheet_config(data: dict) -> SheetConfig:
    unknown = set(data) - {"source", "spreadsheet_id", "folder", "credentials_file", "csv_dir", "default_year", "columns",
                           "spending_sign", "income_categories", "write_log"}
    if unknown:
        raise ConfigError(f"Unknown [sheet] setting(s): {', '.join(sorted(unknown))}.")
    source = data.get("source", "csv")
    if source not in ("csv", "google"):
        raise ConfigError('[sheet] source must be "csv" or "google".')
    sign = data.get("spending_sign", "positive")
    if sign not in SIGNS:
        raise ConfigError(f"[sheet] spending_sign must be one of {SIGNS}.")
    cols = data.get("columns", {})
    if not isinstance(cols, dict) or set(cols) - set(ALIASES) or not all(isinstance(v, str) for v in cols.values()):
        raise ConfigError(f"[sheet.columns] may only set: {', '.join(ALIASES)} (each to a header name).")
    year = data.get("default_year")
    if year is not None and not (isinstance(year, int) and 1990 <= year <= 2100):
        raise ConfigError("[sheet] default_year must be a four-digit year.")
    income = data.get("income_categories", [])
    if not isinstance(income, list) or not all(isinstance(c, str) for c in income):
        raise ConfigError("[sheet] income_categories must be a list of strings.")
    write_log = data.get("write_log", False)
    if not isinstance(write_log, bool):
        raise ConfigError("[sheet] write_log must be true or false.")
    cfg = dict(source=source, default_year=year, columns=cols, spending_sign=sign, income_categories=tuple(income),
               write_log=write_log)
    if source == "google":
        if ("spreadsheet_id" in data) == ("folder" in data) or "credentials_file" not in data:
            raise ConfigError('[sheet] source = "google" needs credentials_file and either spreadsheet_id (one '
                              'spreadsheet with a tab per month) or folder (a Drive folder of spreadsheets).')
        if "folder" in data:
            cfg["folder_id"] = extract_folder_id(str(data["folder"]))
        else:
            cfg["spreadsheet_id"] = extract_spreadsheet_id(str(data["spreadsheet_id"]))
        cfg["credentials_file"] = _path(data["credentials_file"], "credentials_file")
    else:
        if "csv_dir" not in data:
            raise ConfigError('[sheet] source = "csv" needs csv_dir.')
        cfg["csv_dir"] = _path(data["csv_dir"], "csv_dir")
    return SheetConfig(**cfg)


def load_sheet_config(path: Path | None = None) -> SheetConfig:
    path = path or config_path()
    if not path.exists():
        raise NoSpendingLog(f"No config file at {path}. Create one with: python -m checksum sheet init")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path} is not valid TOML: {e}")
    if "sheet" not in data:
        raise NoSpendingLog(f"{path} has no [sheet] section.")
    return parse_sheet_config(data["sheet"])


def load_reconcile_rules(path: Path | None = None):
    """[reconcile] transfer_patterns / ignore_patterns (regexes, case-insensitive). Missing file or section: defaults."""
    from .reconcile import DEFAULT_IGNORE_PATTERNS, DEFAULT_TRANSFER_PATTERNS, Rules

    path = path or config_path()
    try:
        whole = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError:
        whole = {}
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path} is not valid TOML: {e}")
    data = whole.get("reconcile") or {}
    unknown = set(data) - {"transfer_patterns", "ignore_patterns"}
    if unknown:
        raise ConfigError(f"Unknown [reconcile] setting(s): {', '.join(sorted(unknown))}.")
    out = {}
    for key, default in (("transfer_patterns", DEFAULT_TRANSFER_PATTERNS), ("ignore_patterns", DEFAULT_IGNORE_PATTERNS)):
        pats = data.get(key, list(default))
        if not isinstance(pats, list) or not all(isinstance(p, str) for p in pats):
            raise ConfigError(f"[reconcile] {key} must be a list of strings.")
        for p in pats:
            try:
                re.compile(p)
            except re.error as e:
                raise ConfigError(f"[reconcile] {key}: {p!r} is not a valid pattern ({e}).")
        out[key] = tuple(pats)
    out["category_rules"] = _category_rules(whole.get("categories") or {})
    return Rules(**out)


def _category_rules(data: dict) -> tuple[tuple[str, str], ...]:
    """[categories] rules = {"Category" = "regex", ...}."""
    unknown = set(data) - {"rules"}
    if unknown:
        raise ConfigError(f"Unknown [categories] setting(s): {', '.join(sorted(unknown))}.")
    rules = data.get("rules") or {}
    if not isinstance(rules, dict):
        raise ConfigError('[categories] rules must be a table: "Category" = "pattern".')
    out = []
    for cat, pat in rules.items():
        if not isinstance(pat, str) or not cat.strip() or len(cat.strip()) > 40:
            raise ConfigError(f"[categories.rules] {cat!r} must be a category name (up to 40 characters) = \"pattern\".")
        try:
            re.compile(pat)
        except re.error as e:
            raise ConfigError(f"[categories.rules] {cat!r}: {pat!r} is not a valid pattern ({e}).")
        out.append((cat.strip(), pat))
    return tuple(out)


def load_statements_folder(path: Path | None = None) -> Path | None:
    """[statements] folder: where statement PDFs are saved (the web UI's default for folder import). Optional;
    falls back to the spending log's csv_dir (often the same folder). Never raises: it only fills in a form."""
    path = path or config_path()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return None
    folder = (data.get("statements") or {}).get("folder") or (data.get("sheet") or {}).get("csv_dir")
    return Path(folder).expanduser() if isinstance(folder, str) and folder.strip() else None


def load_backup_offsite(path: Path | None = None) -> Path | None:
    """[backup] offsite: the folder for encrypted off-laptop backups, or None. Never raises."""
    path = path or config_path()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return None
    folder = (data.get("backup") or {}).get("offsite")
    return Path(folder).expanduser() if isinstance(folder, str) and folder.strip() else None


def set_backup_offsite(folder: str, path: Path | None = None) -> Path:
    """Write `offsite = "<folder>"` under [backup] in config.toml (creating the file or section if needed)."""
    path = path or config_path()
    ensure_private_dir(path.parent)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    line = "offsite = " + json.dumps(folder)
    if re.search(r"(?m)^\[backup\]\s*$", text):
        section = re.compile(r"(?ms)(^\[backup\]\s*$)(.*?)(?=^\[|\Z)")
        def put(m):
            body = re.sub(r"(?m)^offsite\s*=.*$\n?", "", m.group(2))
            return f"{m.group(1)}\n{line}\n{body.lstrip(chr(10))}"
        text = section.sub(put, text, count=1)
    else:
        text = text.rstrip("\n") + ("\n\n" if text else "") + f"[backup]\n{line}\n"
    tomllib.loads(text)  # never write a file that won't load
    path.write_text(text, encoding="utf-8")
    os.chmod(path, 0o600)
    return path


def write_template(path: Path | None = None) -> Path:
    path = path or config_path()
    if path.exists():
        raise ConfigError(f"{path} already exists; edit it directly.")
    ensure_private_dir(path.parent)
    path.write_text(TEMPLATE, encoding="utf-8")
    os.chmod(path, 0o600)
    return path
