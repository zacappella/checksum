#!/usr/bin/env python3
"""Build a demo Checksum data folder full of FICTIONAL data, for documentation screenshots and trying the app.

    python scripts/seed_demo.py --home /tmp/checksum-demo          # then:
    CHECKSUM_HOME=/tmp/checksum-demo python -m checksum serve

    python scripts/seed_demo.py --home /tmp/checksum-5y --years 5   # statement history back to 5 years ago

Everything is made up: the household (Alex & Sam), the institutions (Maple Credit Union, Summit Bank, Orbit
Financial), merchants and amounts. Statements go through the real import (balances must tie out) and the spending log
through the real CSV sync, so the demo exercises the same code paths as real data. It refuses to write into your real
data folder.
"""
from __future__ import annotations

import argparse
import calendar
import csv
import random
import shutil
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from checksum.config import parse_sheet_config  # noqa: E402
from checksum.models import AccountKind, ParsedStatement, ParsedTransaction  # noqa: E402
from checksum.paths import data_dir  # noqa: E402
from checksum.sheets import CsvFolderSource, sync_sheet  # noqa: E402
from checksum.store import Store  # noqa: E402

MONTHS = [(2026, m) for m in (5, 6, 7, 8, 9, 10)]  # months with statements
LOG_MONTHS = MONTHS + [(2026, 11)]  # the spending log is a month ahead: November is "in progress"
rng = random.Random(7)


def cents(x: float) -> int:
    return int(round(x * 100))


class Book:
    """Transactions per (account, month), plus the spending-log rows that describe them."""

    def __init__(self):
        self.txns: dict[tuple[str, tuple[int, int]], list[tuple[date, int, str]]] = {}
        self.sheet: dict[tuple[int, int], list[list[str]]] = {ym: [] for ym in LOG_MONTHS}

    def add(self, acct, d: date, amount: int, desc: str):
        self.txns.setdefault((acct, (d.year, d.month)), []).append((d, amount, desc))

    def log(self, d: date | None, ym, cost: int | None, merchant, category, payment: int | None = None, notes=""):
        day = "Monthly" if d is None else str(d.day)
        self.sheet[ym].append([day, f"{cost / 100:.2f}" if cost else "-", merchant, category,
                               f"{payment / 100:.2f}" if payment else "", notes])


def build() -> Book:
    b = Book()
    card_spend = {"visa": {}, "orbit": {}}
    for y, m in LOG_MONTHS:
        ym = (y, m)
        last = calendar.monthrange(y, m)[1]
        D = lambda day: date(y, m, min(day, last))
        # --- income (checking) ---
        for day in (1, 15):
            b.add("checking", D(day), cents(3250), "ACH Deposit ACME ROBOTICS PAYROLL")
            b.log(D(day), ym, None, "Acme Robotics", "Salary", cents(3250))
        b.add("checking", D(25), cents(2880), "ACH Deposit NORTHWIND LABS PAYROLL")
        b.log(D(25), ym, None, "Northwind Labs", "Salary", cents(2880))
        # --- fixed bills (checking), logged as Monthly rows ---
        for amt, desc, merchant, cat, day in ((2150, "ACH Withdrawal HARBOR MORTGAGE CO", "Harbor Mortgage", "Housing", 1),
                                              (412.36, "ACH Withdrawal EVERGREEN AUTO FINANCE", "Evergreen Auto", "Car", 5),
                                              (69.99, "ACH Withdrawal FIBERNET INTERNET", "Fibernet", "Utilities", 10)):
            b.add("checking", D(day), -cents(amt), desc)
            b.log(None, ym, cents(amt), merchant, cat)
        power = cents(rng.uniform(88, 175))
        b.add("checking", D(18), -power, "ACH Withdrawal CITY POWER & LIGHT")
        b.log(None, ym, power, "City Power", "Utilities")
        if ym == (2026, 5):  # checks: only you know what they were for
            b.add("checking", D(12), -cents(1200), "CHECK 1042")
            b.add("checking", D(26), -cents(350), "CHECK 1043")
        # --- savings transfer and dividends ---
        b.add("checking", D(20), -cents(500), "Mobile Banking Transfer to Share 0002")
        b.add("savings", D(20), cents(500), "Mobile Banking Transfer from Share 0001")
        b.add("savings", D(last), cents(rng.uniform(18, 24)), "Dividend Deposit")
        # --- Summit Visa: everyday spending ---
        visa = []
        for week, day in enumerate((3, 10, 17, 24)):
            amt = cents(rng.uniform(85, 150) * (1.6 if ym == (2026, 11) else 1))  # November: a grocery spike
            visa.append((D(day), -amt, "FRESHMART #22 RIVERTON", "FreshMart", "Groceries"))
        for day in rng.sample(range(2, 28), 2):
            visa.append((D(day), -cents(rng.uniform(28, 62)), "NOODLE BAR RIVERTON", "Noodle Bar", "Dining"))
        for day in sorted(rng.sample(range(1, 29), 9)):
            visa.append((D(day), -cents(4.75), "SQ *CORNER CAFE", "Corner Cafe", "Coffee"))
        for day in (6, 19):
            visa.append((D(day), -cents(rng.uniform(38, 56)), "QUICKFUEL 0412", "QuickFuel", "Gas"))
        visa.append((D(12), -cents(16.99 if ym >= (2026, 9) else 15.49), "STREAMLY.COM", "Streamly", "Subscriptions"))
        visa.append((D(8), -cents(39), "GYMPLEX MEMBERSHIP", "Gymplex", "Fitness"))
        if ym == (2026, 7):  # bought and returned: a reversal the log doesn't need
            visa += [(D(9), -cents(129), "HOMEGOODS PLUS", None, None), (D(11), cents(129), "HOMEGOODS PLUS", None, None)]
        if ym == (2026, 5):  # before the log was kept up: charges only the built-in category rules can recognize
            visa += [(D(7), -cents(45.10), "SUNOCO 2231 RIVERTON", None, None),
                     (D(15), -cents(32.40), "TST*HARBOR PIZZA", None, None),
                     (D(21), -cents(27.99), "PETCO 1180", None, None)]
        if ym == (2026, 8):  # the card network split one purchase into two charges
            visa += [(D(14), -cents(74.10), "GARDEN CENTER", None, None), (D(14), -cents(0.90), "GARDEN CENTER", None, None)]
            b.log(D(14), ym, cents(75.00), "Garden Center", "Garden")
        for i, (d, amt, desc, merchant, cat) in enumerate(sorted(visa, key=lambda x: x[0])):
            b.add("visa", d, amt, desc)
            if merchant is None:
                continue
            logged = -amt
            if ym == (2026, 9) and merchant == "Noodle Bar" and not any(r[2] == "Noodle Bar" for r in b.sheet[ym]):
                logged = (-amt) + cents(1.80)  # a typo in the log: amount differs
            if ym == (2026, 10) and merchant == "QuickFuel" and d.day == 19:
                continue  # never logged: shows up as "in a statement, not in the sheet"
            b.log(d, ym, logged, merchant, cat)
            if ym == (2026, 8) and merchant == "Corner Cafe" and sum(r[2] == "Corner Cafe" for r in b.sheet[ym]) == 1:
                b.log(d, ym, logged, merchant, cat)  # typed twice: a duplicate-row warning
        card_spend["visa"][ym] = -sum(a for _, a, *_ in visa)
        # --- Orbit card (Sam's): occasional, with an annual fee ---
        orbit = [(D(16), -cents(rng.uniform(18, 35)), "BOOKNOOK", "BookNook", "Books")]
        if m in (6, 9):
            orbit.append((D(22), -cents(rng.uniform(60, 90)), "PET PALACE", "Pet Palace", "Pets"))
        if ym == (2026, 8):
            orbit.append((D(1), -cents(95), "ANNUAL MEMBERSHIP FEE", "Orbit card fee", "Fees"))
        for d, amt, desc, merchant, cat in orbit:
            b.add("orbit", d, amt, desc)
            b.log(d, ym, -amt, merchant, cat)
        card_spend["orbit"][ym] = -sum(a for _, a, *_ in orbit)
        # --- cash, logged only in the sheet ---
        if m in (6, 8, 10):
            b.log(D(13), ym, cents(rng.uniform(15, 30)), "Farmers Market", "Groceries", notes="cash")
        if ym == (2026, 9):  # a typo'd date in the log: an error row
            b.sheet[ym].append(["31", "12.00", "Bakery", "Groceries", "", ""])
    # Card payments from checking, paying last month's spending (seen from both sides: a transfer)
    for i, ym in enumerate(LOG_MONTHS[1:], 1):
        y, m = ym
        for acct, label, day in (("visa", "SUMMIT CARD PAYMENT", 22), ("orbit", "ORBIT EPAY", 24)):
            amt = card_spend[acct][LOG_MONTHS[i - 1]]
            if amt:
                b.add("checking", date(y, m, day), -amt, f"ACH Withdrawal {label}")
                b.add(acct, date(y, m, day), amt, "Payment Thank You")
    # Free-text categories drift: a lowercase label, a variant, a typo and a one-off (see the Categories page).
    for ym, merchant, new in (((2026, 9), "FreshMart", "groceries"), ((2026, 7), "Noodle Bar", "Dining out"),
                              ((2026, 10), "QuickFuel", "Gass"), ((2026, 6), "Farmers Market", "Farm stand")):
        row = next(r for r in b.sheet[ym] if r[2] == merchant)
        row[3] = new
    # Vendor names drift too: a typo and a spacing variant (Categories: Vendors to review).
    for ym, merchant, new in (((2026, 8), "Noodle Bar", "Noodle Barr"), ((2026, 9), "FreshMart", "Fresh Mart")):
        row = next(r for r in b.sheet[ym] if r[2] == merchant)
        row[2] = new
    for ym in LOG_MONTHS:  # the log's own summary rows, like a real budgeting sheet
        rows = b.sheet[ym]
        spent = sum(cents(float(r[1])) for r in rows if r[1] not in ("-", ""))
        earned = sum(cents(float(r[4])) for r in rows if r[4])
        rows += [["", "", "", "", "", ""], ["Total Spent:", f"{spent / 100:.2f}", "", "", "", ""],
                 ["Total Earned:", f"{earned / 100:.2f}", "", "", "", ""]]
    return b


def history(b: Book, years: int) -> list[tuple[int, int]]:
    """Statement-only months before the spending log starts (May 2026), back `years` years from November 2026, for the
    multi-year views: raises and inflation, rent then a mortgage (mid-2023), a car loan (2024), seasonal utilities,
    December gifts and summer trips, a subscription whose price keeps rising, and Sam's card opened in March 2024.
    Uses its own random generator, so the default demo (no history) is unchanged."""
    if years <= 0:
        return []
    h = random.Random(11)
    first = (2026 - years, 12)
    months, (y, m) = [], first
    while (y, m) < MONTHS[0]:
        months.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    spend = {"visa": {}, "orbit": {}}
    for y, m in months:
        last = calendar.monthrange(y, m)[1]
        D = lambda day: date(y, m, min(day, last))
        age = (2026 - y) + (12 - m) / 12  # years before the end of 2026
        grow = lambda base, rate=0.035: base / (1 + rate) ** age
        for day in (1, 15):
            b.add("checking", D(day), cents(grow(3250)), "ACH Deposit ACME ROBOTICS PAYROLL")
        b.add("checking", D(25), cents(grow(2880, 0.03)), "ACH Deposit NORTHWIND LABS PAYROLL")
        if (y, m) < (2023, 7):
            b.add("checking", D(1), -cents(1650 if y < 2023 else 1725), "ACH Withdrawal MAPLEWOOD APTS RENT")
        else:
            b.add("checking", D(1), -cents(2150), "ACH Withdrawal HARBOR MORTGAGE CO")
        if (y, m) >= (2024, 4):
            b.add("checking", D(5), -cents(412.36), "ACH Withdrawal EVERGREEN AUTO FINANCE")
        b.add("checking", D(10), -cents(59.99 if y < 2023 else 64.99 if y < 2025 else 69.99), "ACH Withdrawal FIBERNET INTERNET")
        season = 1 + 0.45 * (m in (1, 2, 7, 8)) + 0.2 * (m in (6, 9, 12))
        b.add("checking", D(18), -cents(grow(95, 0.04) * season * h.uniform(0.9, 1.1)), "ACH Withdrawal CITY POWER & LIGHT")
        b.add("checking", D(20), -cents(300 if y < 2024 else 400), "Mobile Banking Transfer to Share 0002")
        b.add("savings", D(20), cents(300 if y < 2024 else 400), "Mobile Banking Transfer from Share 0001")
        b.add("savings", D(last), cents(h.uniform(4, 20)), "Dividend Deposit")
        visa = []
        for day in (3, 10, 17, 24):
            visa.append((D(day), -cents(grow(100, 0.045) * h.uniform(0.85, 1.35) * (1.3 if m == 12 else 1)), "FRESHMART #22 RIVERTON"))
        for day in h.sample(range(2, 28), 2):
            visa.append((D(day), -cents(h.uniform(28, 62) / (1.04 ** age)), "NOODLE BAR RIVERTON"))
        coffee = 3.95 if y < 2023 else 4.25 if y < 2024 else 4.50 if y < 2025 else 4.75
        for day in sorted(h.sample(range(1, 29), h.randint(6, 10))):
            visa.append((D(day), -cents(coffee), "SQ *CORNER CAFE"))
        for day in (6, 19):
            visa.append((D(day), -cents(h.uniform(36, 58) / (1.02 ** age)), "QUICKFUEL 0412"))
        visa.append((D(12), -cents(11.99 if y < 2023 else 13.49 if y < 2025 else 15.49), "STREAMLY.COM"))
        visa.append((D(8), -cents(35 if y < 2024 else 39), "GYMPLEX MEMBERSHIP"))
        if m == 12:
            visa += [(D(9), -cents(h.uniform(180, 320)), "TOYBARN RIVERTON"), (D(16), -cents(h.uniform(120, 260)), "TOYBARN RIVERTON")]
        if m == 7:
            visa += [(D(2), -cents(h.uniform(620, 900)), "SKYWAY AIR"), (D(14), -cents(h.uniform(380, 520)), "HARBOR INN SEASIDE")]
        for d, a, desc in visa:
            b.add("visa", d, a, desc)
        spend["visa"][(y, m)] = -sum(a for _, a, _ in visa)
        if (y, m) >= (2024, 3):  # Sam's card: opened in March 2024
            orbit = [(D(16), -cents(h.uniform(18, 35)), "BOOKNOOK")]
            if m in (3, 6, 9, 12):
                orbit.append((D(22), -cents(h.uniform(60, 90)), "PET PALACE"))
            if m == 8:
                orbit.append((D(1), -cents(95), "ANNUAL MEMBERSHIP FEE"))
            for d, a, desc in orbit:
                b.add("orbit", d, a, desc)
            spend["orbit"][(y, m)] = -sum(a for _, a, _ in orbit)
    # Card payments: each month pays the previous month's purchases (and May 2026 pays April's).
    for prev, (y, m) in zip(months, months[1:] + [MONTHS[0]]):
        for acct, label, day in (("visa", "SUMMIT CARD PAYMENT", 22), ("orbit", "ORBIT EPAY", 24)):
            amt = spend[acct].get(prev)
            if amt:
                b.add("checking", date(y, m, day), -amt, f"ACH Withdrawal {label}")
                b.add(acct, date(y, m, day), amt, "Payment Thank You")
    return months


ACCOUNTS = {  # key: (name, institution, kind, owner, last4, opening balance)
    "checking": ("Joint checking", "Maple Credit Union", "bank", "joint", "0001", 8000.00),
    "savings": ("Joint savings", "Maple Credit Union", "bank", "joint", "0002", 15000.00),
    "visa": ("Alex's Summit Visa", "Summit Bank", "card", "me", None, 1200.00),
    "orbit": ("Sam's Orbit card", "Orbit Financial", "card", "partner", None, 0.00),
}


def seed(home: Path, years: int = 0) -> None:
    b = build()
    past = history(b, years)
    store = Store(home / "checksum.db")
    for key, (name, inst, kind, owner, last4, opening) in ACCOUNTS.items():
        acct = store.create_account(name, inst, kind, owner, last4)
        bal = cents(opening)
        for y, m in past + MONTHS:
            if key == "orbit" and past and (y, m) < (2024, 3):
                continue  # not opened yet
            txns = sorted(b.txns.get((key, (y, m)), []))
            flow = sum(a for _, a, _ in txns)
            closing = bal + flow if kind == "bank" else bal - flow
            stmt = ParsedStatement(inst, AccountKind(kind), date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1]),
                                   bal, closing, [ParsedTransaction(d, a, desc, 1, i + 1) for i, (d, a, desc) in enumerate(txns)],
                                   source_sha256=f"demo-{key}-{y}{m:02d}")
            store.import_statement(acct.id, stmt)
            bal = closing
    log_dir = home / "spending-log"
    log_dir.mkdir()
    for (y, m), rows in b.sheet.items():
        with open(log_dir / f"{calendar.month_name[m]} {y}.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["Date", "Cost", "Merchant", "Category", "Payment", "Notes"])
            w.writerows(rows)
    (home / "config.toml").write_text(
        f'[sheet]\nsource = "csv"\ncsv_dir = "{log_dir}"\ndefault_year = 2026\nspending_sign = "positive"\n'
        'income_categories = ["Salary"]\n')
    cfg = parse_sheet_config({"source": "csv", "csv_dir": str(log_dir), "default_year": 2026})
    sync_sheet(CsvFolderSource(log_dir), store, cfg)
    store.set_recurring_name("EVERGREEN AUTO", cents(412.36), "Car loan")
    store.set_recurring_name("HARBOR MORTGAGE", cents(2150), "Mortgage")
    essential, non_essential = (b["id"] for b in store.buckets())
    for cat in ("Housing", "Groceries", "Car", "Utilities", "Gas", "Pets", "Home repair"):
        store.set_category_bucket(cat, essential)
    for cat in ("Dining", "Coffee", "Fitness", "Books", "Subscriptions"):
        store.set_category_bucket(cat, non_essential)
    check = store.conn.execute("SELECT id FROM bank_txns WHERE description='CHECK 1042'").fetchone()["id"]
    store.set_txn_category(check, "Home repair")
    # Logging moved into Checksum on November 18: a few entries there (cash, a dinner, a coffee that's also in the
    # spreadsheet), and the spreadsheet's later rows waiting in the inbox.
    for d, cents_, vendor, cat, note in ((date(2026, 11, 20), -2250, "Farmers Market", "Groceries", "cash"),
                                         (date(2026, 11, 21), -475, "Corner Cafe", "Coffee", None),
                                         (date(2026, 11, 23), -4120, "Noodle Bar", "Dining", "with Sam's parents")):
        store.add_log_entry(d, cents_, vendor, cat, note)
    store.set_setting("log_started", "2026-11-18")
    # Monthly bills: the mortgage and internet are Monthly rows in the spreadsheet already; power (amount varies)
    # and the gym are due to be logged with a click.
    for vendor, cat, cents_, day in (("Harbor Mortgage", "Housing", -215000, 1), ("Fibernet", "Utilities", -6999, 10),
                                     ("City Power", "Utilities", -10500, 18), ("Riverton Gym", "Fitness", -4500, None)):
        store.add_bill(vendor, cat, cents_, day, "2026-11")
    if past:  # merchants that only appear before the spending log started
        for merchant, cat in (("MAPLEWOOD APTS", "Housing"), ("TOYBARN RIVERTON", "Gifts"), ("SKYWAY AIR", "Travel"),
                              ("HARBOR INN", "Travel")):
            store.set_merchant_category(merchant, cat)
    store.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--home", required=True, type=Path, help="a new folder for the demo data")
    ap.add_argument("--force", action="store_true", help="replace the folder if it exists")
    ap.add_argument("--years", type=int, default=0, help="also add statement history going back this many years")
    a = ap.parse_args()
    home = a.home.expanduser().resolve()
    if home == data_dir().expanduser().resolve() or (home / "checksum.db").exists() and not a.force:
        print(f"Refusing to write into {home}: it is your data folder or already has data (use --force for a demo "
              "folder you created).", file=sys.stderr)
        return 2
    if home.exists() and a.force:
        if not (home / "spending-log").exists():
            print(f"Refusing to replace {home}: it doesn't look like a demo folder.", file=sys.stderr)
            return 2
        shutil.rmtree(home)
    home.mkdir(parents=True, exist_ok=True)
    seed(home, a.years)
    print(f"Demo data written to {home}\nRun: CHECKSUM_HOME={home} python -m checksum serve")
    return 0


if __name__ == "__main__":
    sys.exit(main())
