"""Config-driven line parser for statements shaped like 'date  description  amount'.

Per-institution differences (labels, sections, sign conventions) live in a
StatementConfig, not in code."""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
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
    # Only rows dated inside the statement period are transactions; other rows (and the lines under them) are
    # ignored. For tables that repeat old items every month, e.g. purchases financed in installments: a purchase
    # counts in the month it was made, not again each month an installment is listed.
    in_period_only: bool = False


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
    # Several documents/accounts in one PDF:
    pages: re.Pattern | None = None  # only pages whose text matches belong to this config (None = all pages)
    undated: re.Pattern | None = None  # undated lines that are transactions dated like the one above them
    #                                    (e.g. a cashback clawback printed under a return)
    segment: re.Pattern | None = None  # a line starting each account (named groups: name, optional key); each
    #                                    account gets its own opening/closing/transactions, the period is shared
    description_after_amount: bool = False  # "date  amount  description" layouts
    trim: re.Pattern | None = None  # removed from every line first (e.g. a side column's text mixed into lines)
    dated_at_end: re.Pattern | None = None  # undated lines, in any section, that are transactions dated on the
    #                                    statement's last day (e.g. "Interest charge $12.34"); $0.00 ones are skipped


def _parse_full_date(s: str) -> date:
    for fmt in ("%m/%d/%Y", "%m/%d/%y", "%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(s.strip(), fmt).date()
        except ValueError:
            pass
    raise ParseError(f"unrecognized date format: {s!r}")


def _parse_start_date(s: str, end: date) -> date:
    """A period start may omit the year ("Jun 1 — Jun 30, 2026"): take it from the end date."""
    try:
        return _parse_full_date(s)
    except ParseError:
        pass
    for fmt in ("%b %d", "%B %d", "%m/%d"):
        try:
            d = datetime.strptime(f"{s.strip()} {end.year}", f"{fmt} %Y").date()
        except ValueError:
            continue
        return d if d <= end else d.replace(year=end.year - 1)
    raise ParseError(f"unrecognized date format: {s!r}")


def find_period(text: str, cfg: StatementConfig) -> tuple[date | None, date | None]:
    """Named groups: end, plus start or days (statements that print only "closing date" and "days in cycle")."""
    m = cfg.period.search(text)
    if not m:
        return None, None
    g = m.groupdict()
    end = _parse_full_date(g["end"])
    if g.get("start"):
        return _parse_start_date(g["start"], end), end
    if g.get("days"):
        return end - timedelta(days=int(g["days"]) - 1), end
    return None, end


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


def parse_lines(lines: list[tuple[int, int, str]], cfg: StatementConfig, sha: str = "", *,
                period: tuple[date | None, date | None] | None = None, label: str = "", key: str = "") -> ParsedStatement:
    """One account's lines -> one statement. `period` overrides the config's period search (segments share one)."""
    text = "\n".join(t for _, _, t in lines)

    start, end = period if period is not None else find_period(text, cfg)
    mo, mc = cfg.opening.search(text), cfg.closing.search(text)
    opening = parse_money(mo.group("amt")) if mo else None
    closing = parse_money(mc.group("amt")) if mc else None

    txns: list[ParsedTransaction] = []
    unparsed: list[Unparsed] = []
    active = not cfg.sections
    sign: int | None = None
    sec_idx: int | None = None
    in_period_only = False
    skipping = False  # under a row ignored because it's dated outside the period

    def cash_of(printed: int) -> int:
        if sign is None:
            return -printed if cfg.invert_printed else printed
        return abs(printed) * sign

    for page, line_no, line in lines:
        if cfg.trim:
            line = cfg.trim.sub("", line).strip()
            if not line:
                continue
        if cfg.skip and cfg.skip.search(line):
            continue
        hit = next(((i, s) for i, s in enumerate(cfg.sections) if s.header.match(line)), None)
        if hit:
            sec_idx, (active, sign) = hit[0], (hit[1].active, hit[1].sign)
            in_period_only, skipping = hit[1].in_period_only, False
            continue
        if cfg.dated_at_end and cfg.dated_at_end.match(line):
            tokens = list(MONEY_RE.finditer(line))
            if not tokens or end is None:
                unparsed.append(Unparsed("money_orphan", page, line_no, line))
            elif parse_money(tokens[-1].group()) != 0:
                desc = re.sub(r"\s+", " ", line[: tokens[0].start()]).strip()
                txns.append(ParsedTransaction(end, cash_of(parse_money(tokens[-1].group())), desc, page, line_no, sec_idx))
            continue
        if not active:
            continue

        dm = _DATE_LINE.match(line)
        if in_period_only:
            if dm:
                try:
                    d = _resolve_date(dm.group("d1"), start, end)
                except (ValueError, ParseError):
                    d = None
                skipping = d is None or start is None or end is None or not (start <= d <= end)
            if skipping:
                continue
        if not dm and cfg.undated and txns and cfg.undated.match(line):
            tokens = list(MONEY_RE.finditer(line))
            if tokens:
                printed = parse_money(tokens[-1].group())
                cash = (-printed if cfg.invert_printed else printed) if sign is None else abs(printed) * sign
                desc = re.sub(r"\s+", " ", line[: tokens[0].start()]).strip()
                txns.append(ParsedTransaction(txns[-1].posted, cash, desc, page, line_no, sec_idx))
                continue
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
            desc = re.sub(r"\s+", " ", rest[tok.end():] if cfg.description_after_amount
                          else rest[: tokens[0].start()]).strip()
            dtok = dm.group("d2") if (cfg.use_second_date and dm.group("d2")) else dm.group("d1")
            try:
                posted = _resolve_date(dtok, start, end)
            except (ValueError, ParseError):
                unparsed.append(Unparsed("date_led", page, line_no, line))
                continue
            txns.append(ParsedTransaction(posted, cash, desc, page, line_no, sec_idx))
        elif MONEY_RE.search(line):
            unparsed.append(Unparsed("money_orphan", page, line_no, line))
        elif txns:
            # Continuation of the previous transaction's description (multi-line merchants).
            txns[-1] = replace(txns[-1], description=f"{txns[-1].description} {line.strip()}")

    return ParsedStatement(cfg.institution, cfg.kind, start, end, opening, closing, txns, unparsed, sha,
                           account_label=label, account_key=key)


def claim_pages(lines: list[tuple[int, int, str]], cfg: StatementConfig) -> list[tuple[int, int, str]]:
    if cfg.pages is None:
        return lines
    by_page: dict[int, list[str]] = {}
    for p, _, t in lines:
        by_page.setdefault(p, []).append(t)
    mine = {p for p, ts in by_page.items() if cfg.pages.search("\n".join(ts))}
    return [ln for ln in lines if ln[0] in mine]


def parse_document(lines: list[tuple[int, int, str]], cfg: StatementConfig, sha: str = "") -> list[ParsedStatement]:
    """The pages this config claims -> one statement per account ([] if it claims no pages)."""
    mine = claim_pages(lines, cfg)
    if not mine:
        return []
    if cfg.segment is None:
        return [parse_lines(mine, cfg, sha)]
    period = find_period("\n".join(t for _, _, t in mine), cfg)
    segments: list[tuple[re.Match, list]] = []
    for ln in mine:
        m = cfg.segment.match(ln[2])
        if m:
            segments.append((m, []))
        elif segments:  # lines before the first account header are a shared preamble (period, totals)
            segments[-1][1].append(ln)
    if not segments:
        raise ParseError(f"{cfg.institution}: no account headers found")
    out = []
    for m, body in segments:
        g = m.groupdict()
        out.append(parse_lines(body, cfg, sha, period=period, label=(g.get("name") or m.group(0)).strip(),
                               key=(g.get("key") or "").strip()))
    return out
