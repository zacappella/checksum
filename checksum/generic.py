"""Config-driven line parser for statements shaped like 'date  description  amount'.

Per-institution differences (labels, sections, sign conventions) live in a
StatementConfig, not in code."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from .models import AccountKind, ParsedStatement, ParsedTransaction, ParseError, Unparsed
from .money import MONEY_RE, parse_money

_DATE = r"\d{1,2}/\d{1,2}(?:/\d{2,4})?"
_DATE_LINE = re.compile(rf"^(?P<d1>{_DATE})(?:\s+(?P<d2>{_DATE}))?\s+(?P<rest>.+)$")


@dataclass(frozen=True)
class Section:
    header: re.Pattern
    sign: int | None  # +1 printed amounts are inflows, -1 outflows, None = use printed sign
    active: bool = True  # False: ignore lines (e.g. daily balance tables) until next header


@dataclass
class StatementConfig:
    institution: str
    kind: AccountKind
    detect: re.Pattern  # matches somewhere in the text if this config applies
    period: re.Pattern  # named groups: start, end (full dates)
    opening: re.Pattern  # named group: amt
    closing: re.Pattern  # named group: amt
    sections: list[Section] = field(default_factory=list)  # empty = always active
    skip: re.Pattern | None = None  # known noise: totals, page footers, headers
    amount_index: int = -1  # which money token on the line is the amount (-2 if a running balance follows)
    invert_printed: bool = False  # for sign=None sections: printed positive means money out (cards)
    use_second_date: bool = False  # two-date layouts: use the posting date


def _parse_full_date(s: str) -> date:
    for fmt in ("%m/%d/%Y", "%m/%d/%y", "%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(s.strip(), fmt).date()
        except ValueError:
            pass
    raise ParseError(f"unrecognized date format: {s!r}")


def _resolve_date(token: str, start: date | None, end: date | None) -> date:
    parts = token.split("/")
    month, day = int(parts[0]), int(parts[1])
    if len(parts) == 3:
        y = int(parts[2])
        return date(y + 2000 if y < 100 else y, month, day)
    if not (start and end):
        raise ParseError("transaction dates have no year and the statement period was not found")
    # Pick the year that lands the date inside the period (handles Dec -> Jan statements).
    for year in sorted({start.year, end.year}):
        try:
            cand = date(year, month, day)
        except ValueError:
            continue
        if start - timedelta(days=7) <= cand <= end + timedelta(days=7):
            return cand
    raise ParseError(f"date {token} cannot be placed in period {start}..{end}")


def parse_lines(lines: list[tuple[int, int, str]], cfg: StatementConfig, sha: str = "") -> ParsedStatement:
    text = "\n".join(t for _, _, t in lines)

    m = cfg.period.search(text)
    start = _parse_full_date(m.group("start")) if m else None
    end = _parse_full_date(m.group("end")) if m else None
    mo, mc = cfg.opening.search(text), cfg.closing.search(text)
    opening = parse_money(mo.group("amt")) if mo else None
    closing = parse_money(mc.group("amt")) if mc else None

    txns: list[ParsedTransaction] = []
    unparsed: list[Unparsed] = []
    active = not cfg.sections
    sign: int | None = None

    for page, line_no, line in lines:
        if cfg.skip and cfg.skip.search(line):
            continue
        hit = next((s for s in cfg.sections if s.header.match(line)), None)
        if hit:
            active, sign = hit.active, hit.sign
            continue
        if not active:
            continue

        dm = _DATE_LINE.match(line)
        if dm:
            rest = dm.group("rest")
            tokens = list(MONEY_RE.finditer(rest))
            try:
                tok = tokens[cfg.amount_index]
            except IndexError:
                unparsed.append(Unparsed("date_led", page, line_no, line))
                continue
            printed = parse_money(tok.group())
            if sign is None:
                cash = -printed if cfg.invert_printed else printed
            else:
                cash = abs(printed) * sign
            desc = re.sub(r"\s+", " ", rest[: tokens[0].start()]).strip()
            dtok = dm.group("d2") if (cfg.use_second_date and dm.group("d2")) else dm.group("d1")
            try:
                posted = _resolve_date(dtok, start, end)
            except (ValueError, ParseError):
                unparsed.append(Unparsed("date_led", page, line_no, line))
                continue
            txns.append(ParsedTransaction(posted, cash, desc, page, line_no))
        elif MONEY_RE.search(line):
            unparsed.append(Unparsed("money_orphan", page, line_no, line))
        elif txns:
            # Continuation of the previous transaction's description (multi-line merchants).
            prev = txns[-1]
            txns[-1] = ParsedTransaction(
                prev.posted, prev.amount_cents, f"{prev.description} {line.strip()}", prev.page, prev.line_no
            )

    return ParsedStatement(cfg.institution, cfg.kind, start, end, opening, closing, txns, unparsed, sha)
