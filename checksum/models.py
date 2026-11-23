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


class ParseError(Exception):
    pass


class NoParserError(ParseError):
    pass
