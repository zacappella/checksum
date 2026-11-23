from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import Enum


class AccountKind(str, Enum):
    BANK = "bank"  # statement balance is an asset: outflows reduce it
    CARD = "card"  # statement balance is an amount owed: purchases increase it


@dataclass(frozen=True)
class ParsedTransaction:
    posted: date
    amount_cents: int  # signed cash flow: negative = money out / purchase
    description: str
    page: int
    line_no: int
    section: int | None = None  # index of the config section it was found in (None = no sections)


@dataclass(frozen=True)
class Unparsed:
    """A line that looked transactional but was not consumed by the parser."""
    kind: str  # "date_led" (hard problem) or "money_orphan" (warning)
    page: int
    line_no: int
    text: str


@dataclass
class ParsedStatement:
    institution: str
    kind: AccountKind
    period_start: date | None
    period_end: date | None
    opening_cents: int | None
    closing_cents: int | None
    transactions: list[ParsedTransaction]
    unparsed: list[Unparsed] = field(default_factory=list)
    source_sha256: str = ""
    # Set when one PDF holds several accounts (e.g. a credit union's share statement): the account's printed
    # name and its short printed id (sub-account number / last digits), used to suggest which stored account it is.
    account_label: str = ""
    account_key: str = ""


class ParseError(Exception):
    pass


class NoParserError(ParseError):
    pass


@dataclass(frozen=True)
class SheetEntry:
    """One spending-log row. amount_cents uses the bank-side convention: negative = money out."""
    row_number: int  # row in the tab, 1-based, counting the header
    entry_date: date
    amount_cents: int
    vendor: str
    category: str | None
    notes: str | None
    raw: tuple[str, ...]
    row_hash: str
    day_known: bool = True  # False for rows like "Monthly" bills: dated the 1st of the tab's month, real day unknown


@dataclass(frozen=True)
class SheetProblem:
    row_number: int  # 0 = the tab as a whole
    severity: str  # "error" (row skipped / tab not read) or "warning" (row kept)
    message: str
    raw: tuple[str, ...] = ()
