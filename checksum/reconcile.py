"""Reconcile the spending log against imported bank and card transactions.

Bank data is the truth; the sheet is checked against it. The sheet has no account column, so matching is pooled
across every imported account. All synced months are matched together, so one bank charge is never used by two
months. Passes, in order:

  1. exact: same sign and amount, date within the window (rows dated "Monthly" match anywhere in their month,
     preferring charges inside it); cheapest pairs first, so each row gets its closest charge;
  2. split: one sheet row = 2-3 charges on the same account, same merchant, close dates, summing exactly
     (card networks sometimes split a purchase: $74.10 + $0.90);
  3. amount differs: same vendor words, close date, amount off by a little (tips, a bill that changed);
  4. what's left is a finding: in the sheet but not in any statement, or in a statement but not in the sheet.

Money moving between your own accounts isn't expected in the sheet: opposite amounts in two imported accounts a few
days apart (a card payment seen from both sides), a charge and its reversal on one account, and descriptions
matching the configured transfer / ignore patterns. Those are set aside (listed, not hidden) unless a sheet row
matches them, e.g. a row that records a transfer from savings.
"""
from __future__ import annotations

import calendar
import hashlib
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from itertools import combinations

# Bank date minus sheet date: charges post a little after the purchase, rarely before.
WINDOW_BEFORE, WINDOW_AFTER = 2, 6
MONTHLY_SLACK = 5  # "Monthly" rows: anywhere in the month, +/- this many days
PAIR_DAYS = 4  # transfer legs / reversals at most this far apart
NEAR_MAX_ABS, NEAR_MAX_FRAC = 5000, 0.30  # amount-differs pass: within $50 and 30%

# Common wording for money moving between your own accounts, and bank noise nobody logs. Override in config.toml:
# [reconcile] transfer_patterns = [...], ignore_patterns = [...]
DEFAULT_TRANSFER_PATTERNS = (
    r"\btransfer (?:to|from) share\b",
    r"\bpayment thank you\b",
    r"\bcrd epay\b",
    r"\binternet transfer from account\b",
    r"\bautopay\b",
)
DEFAULT_IGNORE_PATTERNS = (r"^dividend deposit\b",)
REVERSAL = "reversed charge (refund of the same amount)"

# Apple Cash: each payment can be for something different, and an instant transfer to a bank arrives less its fee.
APPLE_CASH = re.compile(r"\bapple ?cash\b", re.I)
INSTANT_FEES = ((0.017, 25, 2500), (0.015, 25, 1500))  # (rate, minimum, maximum) in cents: from 2026-02-18, and before


def is_apple_cash(text: str) -> bool:
    return bool(APPLE_CASH.search(text or ""))


def is_instant_fee(sent: int, fee: int) -> bool:
    """Whether `fee` is what an instant transfer of `sent` costs (both positive cents), give or take a cent."""
    return fee > 0 and any(abs(fee - min(max(sent * rate, low), high)) <= 1 for rate, low, high in INSTANT_FEES)


@dataclass(frozen=True)
class SheetRow:
    key: str  # stable: tab + row content hash
    tab: str
    year: int
    month: int
    row_number: int
    entry_date: date
    day_known: bool
    amount_cents: int
    vendor: str
    category: str | None = None


@dataclass(frozen=True)
class BankRow:
    key: str  # stable: account + row hash
    id: int
    account_id: int
    account: str
    posted: date
    amount_cents: int
    description: str


@dataclass
class Rules:
    transfer_patterns: tuple[str, ...] = DEFAULT_TRANSFER_PATTERNS
    ignore_patterns: tuple[str, ...] = DEFAULT_IGNORE_PATTERNS
    # [categories] rules from config.toml: (category, description regex), tried before the built-in category rules.
    category_rules: tuple[tuple[str, str], ...] = ()

    def __post_init__(self):
        self._transfer = [re.compile(p, re.I) for p in self.transfer_patterns]
        self._ignore = [re.compile(p, re.I) for p in self.ignore_patterns]


@dataclass
class Match:
    sheet: SheetRow
    bank: list[BankRow]
    kind: str  # exact | split | amount_differs

    @property
    def difference_cents(self) -> int:
        return sum(b.amount_cents for b in self.bank) - self.sheet.amount_cents


@dataclass
class Finding:
    kind: str  # sheet_only | bank_only | amount_differs
    month: str  # "YYYY-MM"
    fingerprint: str
    sheet: SheetRow | None = None
    bank: list[BankRow] = field(default_factory=list)

    @property
    def summary(self) -> str:
        if self.kind == "sheet_only":
            s = self.sheet
            return f"In the sheet, not in any statement: {s.tab} row {s.row_number}, {s.vendor} {s.amount_cents / 100:.2f}"
        if self.kind == "bank_only":
            b = self.bank[0]
            return f"In a statement, not in the sheet: {b.posted} {b.account}, {b.description[:60]} {b.amount_cents / 100:.2f}"
        s, b = self.sheet, self.bank[0]
        return f"Amount differs: {s.tab} row {s.row_number} {s.vendor} {s.amount_cents / 100:.2f} vs {b.description[:40]} {b.amount_cents / 100:.2f}"


@dataclass
class MonthResult:
    month: str
    matches: list[Match] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    set_aside: list[tuple[BankRow, str]] = field(default_factory=list)  # (txn, why it isn't expected in the sheet)
    sheet_rows: int = 0
    bank_rows: int = 0
    # The month ends after the latest date any statement covers: its statements aren't out yet. Sheet rows on dates
    # no statement covers wait here instead of becoming "in the sheet, not in any statement" findings.
    in_progress: bool = False
    waiting: list[SheetRow] = field(default_factory=list)


def month_key(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def month_bounds(year: int, month: int) -> tuple[date, date]:
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def _fp(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:24]


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{3,}", text.lower())}


def _vendor_hit(vendor: str, description: str) -> bool:
    """Any 3+ letter word of the sheet's vendor appears in the bank description ("Fibernet" in "ACH FIBERNET-INTERNET")."""
    desc = description.lower()
    return any(w in desc for w in _words(vendor) - {"the", "and", "inc", "llc", "com", "www", "store"})


def _cost(s: SheetRow, b: BankRow) -> int | None:
    """Days of mismatch for a candidate pair, or None if outside the window."""
    if s.day_known:
        delta = (b.posted - s.entry_date).days
        return abs(delta) if -WINDOW_BEFORE <= delta <= WINDOW_AFTER else None
    first, last = month_bounds(s.year, s.month)
    if first <= b.posted <= last:
        return 0
    off = (first - b.posted).days if b.posted < first else (b.posted - last).days
    return off if off <= MONTHLY_SLACK else None


def classify_bank(bank: list[BankRow], rules: Rules, partners: dict[str, str] | None = None,
                  fees: dict[str, int] | None = None) -> dict[str, str]:
    """Bank keys that aren't expected in the sheet, with the reason. `partners` (filled in if given) maps each leg of
    a reversed charge to the other leg; `fees` maps a deposit that arrived less an instant-transfer fee to that fee."""
    why: dict[str, str] = {}
    fees = {} if fees is None else fees
    partners = {} if partners is None else partners
    for b in bank:
        if any(p.search(b.description) for p in rules._ignore):
            why[b.key] = "ignored by rule (e.g. dividends)"
    by_amount: dict[int, list[BankRow]] = {}
    for b in bank:
        by_amount.setdefault(b.amount_cents, []).append(b)
    pairs = []
    for b in bank:
        if b.amount_cents <= 0:
            continue
        for o in by_amount.get(-b.amount_cents, []):
            gap = abs((b.posted - o.posted).days)
            if gap <= PAIR_DAYS:
                pairs.append((gap, b.account_id == o.account_id, b, o))
    used: set[str] = set()
    for gap, same_account, b, o in sorted(pairs, key=lambda p: (p[0], p[1], p[2].posted, p[2].id, p[3].id)):
        if b.key in used or o.key in used:
            continue
        if same_account:  # a charge and its refund/reversal on one account: only when it's the same merchant
            if (_words(b.description) & _words(o.description)) and gap <= PAIR_DAYS:
                why.setdefault(b.key, REVERSAL)
                why.setdefault(o.key, REVERSAL)
                partners[b.key], partners[o.key] = o.key, b.key
                used |= {b.key, o.key}
            continue
        why.setdefault(b.key, f"transfer from {o.account}")
        why.setdefault(o.key, f"transfer to {b.account}")
        used |= {b.key, o.key}
    # Apple Cash sent from one account and cashed out to another with an instant transfer: the deposit is short by the
    # fee. Only after every exact pair is taken.
    cash = [b for b in bank if b.key not in why and is_apple_cash(b.description)]
    short = [(abs((b.posted - o.posted).days), b.posted, b.id, o.id, b, o) for b in cash if b.amount_cents > 0
             for o in cash if o.amount_cents < 0 and o.account_id != b.account_id
             and abs((b.posted - o.posted).days) <= PAIR_DAYS
             and is_instant_fee(-o.amount_cents, -o.amount_cents - b.amount_cents)]
    for *_, b, o in sorted(short, key=lambda p: p[:4]):
        if b.key in why or o.key in why:
            continue
        fees[b.key] = -o.amount_cents - b.amount_cents
        why[b.key] = f"transfer from {o.account}, less the ${fees[b.key] / 100:,.2f} instant-transfer fee"
        why[o.key] = f"transfer to {b.account}"
    for b in bank:
        if b.key not in why and any(p.search(b.description) for p in rules._transfer):
            why[b.key] = "transfer or card payment (by description)"
    return why


def awaiting_statements(s: SheetRow, covered_until: date | None) -> bool:
    """A sheet row dated after the latest date any statement covers (a Monthly row: in a month ending after it)."""
    if covered_until is None:
        return False
    return (s.entry_date if s.day_known else month_bounds(s.year, s.month)[1]) > covered_until


def reconcile(sheet: list[SheetRow], bank: list[BankRow], months: list[tuple[int, int]],
              rules: Rules | None = None, covered_until: date | None = None) -> dict[str, MonthResult]:
    """months: the (year, month) of each synced sheet tab. covered_until: the latest date any imported statement
    covers; sheet rows after it are waiting for statements, not findings. Returns a result per "YYYY-MM"."""
    rules = rules or Rules()
    partners: dict[str, str] = {}
    set_aside = classify_bank(bank, rules, partners)
    free_sheet = {s.key: s for s in sheet}
    free_bank = {b.key: b for b in bank}
    matches: list[Match] = []

    # 1. exact amount, cheapest pairs first; prefer charges that aren't transfers when costs tie
    pairs = []
    by_amount: dict[int, list[BankRow]] = {}
    for b in bank:
        by_amount.setdefault(b.amount_cents, []).append(b)
    for s in sheet:
        for b in by_amount.get(s.amount_cents, []):
            c = _cost(s, b)
            if c is not None:
                pairs.append((c, b.key in set_aside, s.entry_date, s.row_number, b.posted, b.id, s, b))
    for *_, s, b in sorted(pairs, key=lambda p: p[:6]):
        if s.key in free_sheet and b.key in free_bank:
            del free_sheet[s.key], free_bank[b.key]
            matches.append(Match(s, [b], "exact"))

    # 2. split charges: 2-3 charges on one account, same merchant, summing to the row
    for s in sorted(free_sheet.values(), key=lambda s: (s.entry_date, s.row_number)):
        cands = [b for b in free_bank.values() if b.key not in set_aside and (b.amount_cents < 0) == (s.amount_cents < 0)
                 and _cost(s, b) is not None]
        found = None
        for n in (2, 3):
            for combo in combinations(sorted(cands, key=lambda b: (b.posted, b.id)), n):
                if (sum(b.amount_cents for b in combo) == s.amount_cents and len({b.account_id for b in combo}) == 1
                        and len(set.intersection(*(_words(b.description) for b in combo)))):
                    found = list(combo)
                    break
            if found:
                break
        if found:
            del free_sheet[s.key]
            for b in found:
                del free_bank[b.key]
            matches.append(Match(s, found, "split"))

    # 3. amount differs: same vendor words, in the window, amount off by a little
    near = []
    for s in free_sheet.values():
        for b in free_bank.values():
            if b.key in set_aside or (b.amount_cents < 0) != (s.amount_cents < 0) or _cost(s, b) is None:
                continue
            diff = abs(b.amount_cents - s.amount_cents)
            if diff <= NEAR_MAX_ABS and diff <= NEAR_MAX_FRAC * abs(s.amount_cents) and _vendor_hit(s.vendor, b.description):
                near.append((diff, _cost(s, b), s.row_number, b.id, s, b))
    for *_, s, b in sorted(near, key=lambda p: p[:4]):
        if s.key in free_sheet and b.key in free_bank:
            del free_sheet[s.key], free_bank[b.key]
            matches.append(Match(s, [b], "amount_differs"))

    # A reversal only cancels out if neither side is in the sheet: a logged charge needs its refund logged too.
    for key, other in partners.items():
        if key in free_bank and other not in free_bank:
            set_aside.pop(key, None)

    # 4. per-month results
    wanted = {f"{y:04d}-{m:02d}" for y, m in months}
    out = {k: MonthResult(k) for k in sorted(wanted)}
    for s in sheet:
        k = f"{s.year:04d}-{s.month:02d}"
        if k in out:
            out[k].sheet_rows += 1
    for m in matches:
        k = f"{m.sheet.year:04d}-{m.sheet.month:02d}"
        if k not in out:
            continue
        out[k].matches.append(m)
        if m.kind == "amount_differs":
            out[k].findings.append(Finding("amount_differs", k, _fp("D", m.sheet.key, *(b.key for b in m.bank)),
                                           m.sheet, m.bank))
    for k, r in out.items():
        r.in_progress = covered_until is not None and month_bounds(*map(int, k.split("-")))[1] > covered_until
    for s in free_sheet.values():
        k = f"{s.year:04d}-{s.month:02d}"
        if k not in out:
            continue
        if awaiting_statements(s, covered_until):
            out[k].waiting.append(s)
        else:
            out[k].findings.append(Finding("sheet_only", k, _fp("S", s.key), s))
    for b in bank:
        k = month_key(b.posted)
        if k not in out:
            continue
        out[k].bank_rows += 1
        if b.key in free_bank:
            if b.key in set_aside:
                out[k].set_aside.append((b, set_aside[b.key]))
            else:
                out[k].findings.append(Finding("bank_only", k, _fp("B", b.key), bank=[b]))
    order = {"amount_differs": 0, "bank_only": 1, "sheet_only": 2}
    for r in out.values():
        r.matches.sort(key=lambda m: (m.sheet.entry_date, m.sheet.row_number))
        r.findings.sort(key=lambda f: (order[f.kind], (f.sheet.entry_date if f.sheet else f.bank[0].posted)))
        r.set_aside.sort(key=lambda t: (t[0].posted, t[0].id))
        r.waiting.sort(key=lambda s: (s.entry_date, s.row_number))
    return out
