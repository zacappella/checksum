"""Turn the raw rows of one month's tab into SheetEntry objects plus a list of problems.

Pure functions, no I/O. The tab name supplies the year and month; the sheet's day column can be just a day number.
Anything that cannot be read becomes a SheetProblem (never silently dropped): the point of this app is catching
mistakes in the log, so a row we can't parse is itself a finding.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from .models import SheetEntry, SheetProblem

MONTHS = {m: i for i, names in enumerate(
    ["jan january", "feb february", "mar march", "apr april", "may", "jun june", "jul july", "aug august",
     "sep sept september", "oct october", "nov november", "dec december"], 1) for m in names.split()}
_MONTH_RX = "|".join(sorted(MONTHS, key=len, reverse=True))

ALIASES = {
    "date": ("date", "day", "dt", "when", "day of month"),
    "amount": ("amount", "amt", "cost", "price", "spent", "debit", "total spent"),
    "vendor": ("vendor", "merchant", "payee", "store", "description", "where", "place"),
    "category": ("category", "cat", "type", "categories"),
    "notes": ("notes", "note", "memo", "comment", "comments"),
    # Optional second amount column for money coming in (sheets with separate "Cost" and "Payment"/"Earned" columns).
    # A cell there that isn't an amount (e.g. "Visa" in a payment-method column) is ignored.
    "income": ("income", "earned", "payment", "payments", "deposit", "deposits", "received", "money in"),
}
REQUIRED = ("date", "amount", "vendor")
MAX_HEADER_SCAN = 15
SIGNS = ("positive", "negative")
_TOTAL_LABEL = re.compile(r"(?:grand |sub)?totals?(?: \w+)?:?|sum:?|delta:?|net:?|difference:?|notes?:?|comments?:?", re.I)
_DASH = {"-", "–", "—"}  # spreadsheet "accounting" format shows an empty/zero amount as a dash
# Date cells meaning "every month, no particular day" (fixed bills listed at the top of a month tab).
UNDATED_WORDS = {"monthly", "recurring", "autopay", "auto pay", "bill", "bills", "fixed"}


class TabError(Exception):
    """The tab as a whole can't be read (e.g. no header row)."""


def parse_tab_name(name: str, default_year: int | None = None) -> tuple[int, int] | None:
    """'Jan 2026', 'January 2026', '2026-01', '01/2026', "Jan '26" -> (year, month); None if it isn't a month tab."""
    if " - " in name:  # Google's CSV download is named "<Spreadsheet> - <Tab>": either part may name the month
        found = {parse_tab_name(part, default_year) for part in name.split(" - ")} - {None}
        if len(found) == 1:
            return found.pop()
    t = re.sub(r"[’'`]", "", name.strip().lower())
    t = re.sub(r"\s+", " ", t)
    m = re.fullmatch(rf"({_MONTH_RX})[\s\-_/.,]*(\d{{4}}|\d{{2}})?", t)
    if m:
        year = m.group(2)
        y = (int(year) + (2000 if len(year) == 2 else 0)) if year else default_year
        return (y, MONTHS[m.group(1)]) if y else None
    m = re.fullmatch(rf"(\d{{4}})[\s\-_/.]*({_MONTH_RX}|\d{{1,2}})", t)
    if m:
        mon = MONTHS.get(m.group(2)) or int(m.group(2))
        return (int(m.group(1)), mon) if 1 <= mon <= 12 else None
    m = re.fullmatch(r"(\d{1,2})[\s\-_/.]*(\d{4})", t)
    if m and 1 <= int(m.group(1)) <= 12:
        return int(m.group(2)), int(m.group(1))
    return None


def parse_amount(text: str) -> int:
    """'$1,234.50' -> 123450, '(12)' / '-12' / '12-' -> -1200. Raises ValueError with a human-readable reason."""
    t = (text or "").strip().replace("−", "-").replace(" ", " ")
    if not t:
        raise ValueError("amount is empty")
    neg = (t.startswith("(") and t.endswith(")")) or t.startswith("-") or t.endswith("-")
    core = re.sub(r"[()$\s-]", "", t)
    if not re.fullmatch(r"(?:\d{1,3}(?:,\d{3})+|\d+)?(?:\.\d{1,2})?", core) or not re.search(r"\d", core):
        raise ValueError(f"{text.strip()!r} is not a valid dollar amount")
    cents = int((Decimal(core.replace(",", "")) * 100).to_integral_value())
    return -cents if neg else cents


_FULL_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%B %d, %Y", "%b %d, %Y", "%B %d %Y", "%b %d %Y",
                 "%d-%b-%Y", "%d %b %Y", "%m-%d-%Y")
_NOYEAR_FORMATS = ("%m/%d", "%m-%d", "%b %d", "%B %d", "%d-%b", "%d %b", "%d %B")


def parse_entry_date(text: str, tab_year: int, tab_month: int) -> date:
    t = re.sub(r"\s+", " ", (text or "").strip().rstrip("."))
    if not t:
        raise ValueError("date is empty")
    if re.fullmatch(r"\d{1,2}", t):
        try:
            return date(tab_year, tab_month, int(t))
        except ValueError:
            raise ValueError(f"day {t} does not exist in {tab_year}-{tab_month:02d}")
    for fmt in _FULL_FORMATS:
        try:
            return datetime.strptime(t, fmt).date()
        except ValueError:
            pass
    for fmt in _NOYEAR_FORMATS:
        # choose the year that puts the date closest to the tab's month (handles a Jan tab holding "12/31")
        best = None
        for y in (tab_year - 1, tab_year, tab_year + 1):
            try:
                d = datetime.strptime(f"{t} {y}", fmt + " %Y").date()
            except ValueError:
                continue
            dist = abs((d.year - tab_year) * 12 + d.month - tab_month)
            if best is None or dist < best[0]:
                best = (dist, d)
        if best:
            return best[1]
    raise ValueError(f"{text.strip()!r} is not a recognizable date")


def _norm_header(s: str) -> str:
    return re.sub(r"\s+", " ", s.strip().lower()).rstrip(":")


@dataclass(frozen=True)
class Columns:
    index: dict[str, int]  # field -> column index (category/notes optional)
    header_row: int  # 1-based
    labels: dict[str, str]  # field -> header text as written (for display)
    warnings: tuple[str, ...] = ()


def find_columns(rows: list[list[str]], overrides: dict[str, str] | None = None) -> Columns:
    overrides = {k: _norm_header(v) for k, v in (overrides or {}).items()}
    for r_i, row in enumerate(rows[:MAX_HEADER_SCAN]):
        cells = [_norm_header(c) for c in row]
        index, labels, warns = {}, {}, []
        for fld, aliases in ALIASES.items():
            wanted = (overrides[fld],) if fld in overrides else aliases
            hits = [i for i, c in enumerate(cells) if c in wanted]
            if hits:
                index[fld], labels[fld] = hits[0], row[hits[0]].strip()
                if len(hits) > 1:
                    warns.append(f"Several columns look like '{fld}'; using the first ({row[hits[0]].strip()!r}).")
        if all(f in index for f in REQUIRED):
            if len(set(index.values())) != len(index):
                warns.append("Two fields map to the same column; check the column mapping in config.toml.")
            return Columns(index, r_i + 1, labels, tuple(warns))
    raise TabError(f"No header row found in the first {MAX_HEADER_SCAN} rows. Looking for columns for "
                   f"{', '.join(REQUIRED)} (e.g. Date, Amount, Vendor). Rename the headers or set [sheet.columns] in config.toml.")


@dataclass
class ParsedTab:
    year: int
    month: int
    entries: list[SheetEntry] = field(default_factory=list)
    problems: list[SheetProblem] = field(default_factory=list)
    rows_read: int = 0
    ignored_rows: int = 0
    columns: Columns | None = None


def _cell(row: list[str], idx: int | None) -> str:
    return row[idx].strip() if idx is not None and idx < len(row) else ""


def _hash(d: date, cents: int, vendor: str, n: int) -> str:
    key = f"{d.isoformat()}|{cents}|{re.sub(chr(32) + '+', ' ', vendor.upper()).strip()}|{n}"
    return hashlib.sha256(key.encode()).hexdigest()[:24]


def parse_tab(rows: list[list[str]], year: int, month: int, *, columns: dict[str, str] | None = None,
              spending_sign: str = "positive", income_categories: tuple[str, ...] = ()) -> ParsedTab:
    if spending_sign not in SIGNS:
        raise ValueError(f"spending_sign must be one of {SIGNS}")
    out = ParsedTab(year, month)
    try:
        cols = find_columns(rows, columns)
    except TabError as e:
        out.problems.append(SheetProblem(0, "error", str(e)))
        return out
    out.columns = cols
    out.problems += [SheetProblem(cols.header_row, "warning", w) for w in cols.warnings]
    ix = cols.index
    income = {c.strip().lower() for c in income_categories}
    seen: Counter = Counter()
    first_row: dict[tuple, int] = {}

    for r_i in range(cols.header_row, len(rows)):
        row, rn = rows[r_i], r_i + 1
        raw = tuple(c.strip() for c in row)
        if not any(raw):
            continue
        out.rows_read += 1
        d_txt, a_txt, v_txt = (_cell(row, ix[f]) for f in REQUIRED)
        a_txt = "" if a_txt in _DASH else a_txt
        in_txt = _cell(row, ix.get("income")) if ix.get("income") not in (None, ix["amount"]) else ""
        in_txt = "" if in_txt in _DASH else in_txt
        try:
            in_cents = abs(parse_amount(in_txt)) if in_txt else None
        except ValueError:
            in_cents = None  # not an amount: a payment-method column, not an income column
        cat = _cell(row, ix.get("category")) or None
        notes = _cell(row, ix.get("notes")) or None
        if not (d_txt or a_txt or v_txt or in_cents):
            out.ignored_rows += 1
            if cat or notes:
                out.problems.append(SheetProblem(rn, "warning", "Row has a category or note but no date, amount or vendor.", raw))
            continue
        if _TOTAL_LABEL.fullmatch(d_txt) or (not d_txt and (_TOTAL_LABEL.fullmatch(v_txt) or _TOTAL_LABEL.fullmatch(raw[0]))):
            out.ignored_rows += 1  # a totals row, not a purchase ("Total Wine" with a date is still a purchase)
            continue
        day_known = d_txt.lower() not in UNDATED_WORDS
        try:
            d = parse_entry_date(d_txt, year, month) if day_known else date(year, month, 1)
        except ValueError as e:
            out.problems.append(SheetProblem(rn, "error", f"Row skipped: {e}.", raw))
            continue
        if in_cents is not None:  # money in, from the income column
            if a_txt:
                out.problems.append(SheetProblem(
                    rn, "error", f"Row skipped: it has both a {cols.labels['amount']!r} and a "
                                 f"{cols.labels['income']!r} amount; which one is it?", raw))
                continue
            cents = in_cents
        else:
            try:
                cents = parse_amount(a_txt)
            except ValueError as e:
                out.problems.append(SheetProblem(rn, "error", f"Row skipped: {e}.", raw))
                continue
            if spending_sign == "positive":
                cents = cents if (cat and cat.lower() in income) else -cents
            elif cat and cat.lower() in income:
                pass  # negative-spending sheets already write income as positive
        if not v_txt:
            out.problems.append(SheetProblem(rn, "warning", "No vendor.", raw))
        if cents == 0:
            out.problems.append(SheetProblem(rn, "warning", "Amount is zero.", raw))
        if (d.year, d.month) != (year, month):
            out.problems.append(SheetProblem(
                rn, "warning", f"Date {d.isoformat()} is outside this tab's month ({year}-{month:02d}); typo?", raw))
        key = (d, cents, re.sub(r"\s+", " ", v_txt.upper()).strip())
        if seen[key]:
            out.problems.append(SheetProblem(
                rn, "warning", f"Same date, amount and vendor as row {first_row[key]}: a duplicate entry, or two "
                               "identical purchases?", raw))
        else:
            first_row[key] = rn
        out.entries.append(SheetEntry(rn, d, cents, v_txt or "(no vendor)", cat, notes, raw,
                                      _hash(d, cents, v_txt, seen[key]), day_known))
        seen[key] += 1
    return out
