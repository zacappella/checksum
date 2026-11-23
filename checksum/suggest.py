"""Draft an institution config from a statement's extracted text.

The statement's own arithmetic is the oracle: opening balance + transactions = closing balance. We enumerate
the plausible interpretations (which sections are money in / money out / ignorable, which money column is the
amount, bank vs card) and keep the ones that tie out. Keyword guesses break ties, and the result says plainly
when balances alone cannot prove the direction of money flow. The output is a DRAFT to review, not a verdict.
"""
from __future__ import annotations

import itertools
import re
from collections import defaultdict
from dataclasses import dataclass, field, replace

from .generic import Section, StatementConfig, parse_lines
from .models import AccountKind, ParsedStatement
from .money import MONEY_RE, parse_money
from .validate import ValidationReport, validate

Line = tuple[int, int, str]

DATE_LED = re.compile(r"^\d{1,2}/\d{1,2}(?:/\d{2,4})?\s")
TWO_DATES = re.compile(r"^\d{1,2}/\d{1,2}(?:/\d{2,4})?\s+\d{1,2}/\d{1,2}(?:/\d{2,4})?\s")
PERIOD_RE = re.compile(
    r"(?P<pre>.*?)(?P<s>\d{1,2}/\d{1,2}/\d{2,4})\s*(?:-|–|—|to|through|thru)\s*(?P<e>\d{1,2}/\d{1,2}/\d{2,4})", re.I)
OPENING_WORDS = ("beginning balance", "previous balance", "opening balance", "balance forward",
                 "starting balance", "previous statement balance")
CLOSING_WORDS = ("ending balance", "new balance", "closing balance", "statement balance", "balance this statement")
CARD_HINTS = re.compile(r"minimum payment|payment due|credit limit|credit line|new balance|previous balance", re.I)
INSTITUTION_WORDS = re.compile(r"bank|credit union|card|visa|mastercard|financial|savings|trust", re.I)
HEADER_VOCAB = re.compile(
    r"deposit|withdrawal|debit|credit|purchase|payment|fee|interest|check|transaction|activity|adjustment|"
    r"charge|summary|transfer|ledger", re.I)
NEVER = r"(?!x)x"  # placeholder for something we could not find
STATES = ("in", "out", "printed", "inactive")
MAX_SECTIONS = 6


@dataclass
class Suggestion:
    module_text: str
    config: StatementConfig
    verified: bool  # the draft parses this statement and its balances tie out
    notes: list[str]  # things a human must review
    statement: ParsedStatement
    report: ValidationReport
    slug: str = "draft"


# ---------- small helpers ----------

def _esc(s: str) -> str:
    return re.escape(s).replace("\\ ", " ")


def _is_txn_line(t: str) -> bool:
    return bool(DATE_LED.match(t) and MONEY_RE.search(t))


def _label_before_money(t: str) -> str | None:
    m = MONEY_RE.search(t)
    return t[: m.start()].strip() if m else None


def _norm(t: str) -> str:
    return re.sub(r"\d+", "#", t)


def _lit(s: str) -> str:
    """Python literal for a regex: a raw string when that is safe, else repr()."""
    if '"' in s or "\n" in s or s.endswith("\\"):
        return repr(s)
    return 'r"' + s + '"'


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "draft"


# ---------- finding the pieces ----------

def _find_detect(lines: list[Line]) -> str | None:
    cands = []
    for page, _, t in lines:
        if page != 1:
            break
        if (4 <= len(t) <= 60 and re.search(r"[A-Za-z]{3}", t) and not re.search(r"\d{4,}", t)
                and not MONEY_RE.search(t) and not DATE_LED.match(t)):
            cands.append(t)
    return next((c for c in cands if INSTITUTION_WORDS.search(c)), cands[0] if cands else None)


def _find_period(lines: list[Line]) -> str | None:
    for _, _, t in lines:
        m = PERIOD_RE.search(t)
        if m:
            pre = m.group("pre").strip()
            core = (r"\s*(?P<start>\d{1,2}/\d{1,2}/\d{2,4})\s*(?:-|–|—|to|through|thru)\s*"
                    r"(?P<end>\d{1,2}/\d{1,2}/\d{2,4})")
            return (_esc(pre) + core) if pre else core.lstrip(r"\s*")
    return None


def _find_balance(lines: list[Line], words: tuple[str, ...]) -> str | None:
    for _, _, t in lines:
        label = _label_before_money(t)
        if label and any(label.lower().startswith(w) for w in words):
            # Same line, money only: the label can recur elsewhere (e.g. "Ending Balance 1234******" in an
            # account summary), and re.search over the whole text would otherwise capture that instead.
            return _esc(label) + r"[^\S\n]*(?P<amt>" + MONEY_RE.pattern + ")"
    return None


def _is_header_like(t: str, strategy: str) -> bool:
    if MONEY_RE.search(t) or DATE_LED.match(t):
        return False
    if len(t) > 60 or len(t.split()) > 8 or re.search(r"\d{4,}", t):
        return False
    if strategy == "vocab":
        return bool(HEADER_VOCAB.search(t))
    letters = [c for c in t if c.isalpha()]
    return len(letters) >= 6 and sum(c.isupper() for c in letters) / len(letters) >= 0.8


def _find_headers(lines: list[Line], strategy: str) -> list[str]:
    """Header-like lines that introduce a run of transaction-shaped lines (<=2 column-title lines between)."""
    headers, seen, cur, gap = [], set(), None, 0
    for _, _, t in lines:
        if _is_header_like(t, strategy):
            cur, gap = t, 0
        elif _is_txn_line(t):
            if cur is not None and gap <= 2 and cur.lower() not in seen:
                seen.add(cur.lower())
                headers.append(cur)
            cur = None
        elif cur is not None:
            gap += 1
    return headers


def _boilerplate(lines: list[Line], headers: list[str]) -> list[str]:
    """Patterns for lines repeating across pages (page footers, 'continued' banners) that are not section headers."""
    pages: dict[str, set[int]] = defaultdict(set)
    for p, _, t in lines:
        pages[_norm(t)].add(p)
    header_norms = {_norm(h).lower() for h in headers}
    pats = []
    for p, _, t in lines:
        k = _norm(t)
        if len(pages[k]) >= 2 and not MONEY_RE.search(t) and not DATE_LED.match(t) and k.lower() not in header_norms:
            pat = _esc(k).replace("\\#", r"\d+")
            if pat not in pats:
                pats.append(pat)
    return pats


def _guess_state(header: str, kind: AccountKind) -> str:
    t = header.lower()
    if re.search(r"summary|daily|ledger", t):
        return "inactive"
    if re.search(r"deposit|credit|refund|received", t):
        return "in"
    if re.search(r"withdrawal|debit|purchase|fee|charge|check", t):
        return "out"
    if "payment" in t:
        return "in" if kind is AccountKind.CARD else "out"
    return "printed"


def _compile_skip(pats: list[str]) -> re.Pattern | None:
    return re.compile("^(?:" + "|".join(pats) + ")", re.I) if pats else None


# ---------- the oracle ----------

def _search(lines, base: StatementConfig, headers: list[str], kind_guess: AccountKind, two_dates: bool):
    """Return (best_solution, n_best_ties, other_kind_also_balances)."""
    sols = []

    def balanced(kind, opening, closing, total):
        return (opening + total == closing) if kind is AccountKind.BANK else (opening - total == closing)

    for idx in (-1, -2):
        common = dict(amount_index=idx, use_second_date=two_dates, skip=base.skip)
        # Family A: no sections, amounts used as printed (or inverted)
        stmt = parse_lines(lines, replace(base, sections=[], **common))
        if stmt.opening_cents is not None and stmt.closing_cents is not None and stmt.transactions:
            S = sum(t.amount_cents for t in stmt.transactions)
            for invert, kind in itertools.product((False, True), (AccountKind.BANK, AccountKind.CARD)):
                if balanced(kind, stmt.opening_cents, stmt.closing_cents, -S if invert else S):
                    score = 2 + (3 if kind is kind_guess else 0) + (1 if idx == -1 else 0) + (0.5 if not invert else 0)
                    sols.append((score, dict(idx=idx, invert=invert, kind=kind, states=None)))
        # Family B: sections, each in one of four states, solved arithmetically from per-section sums
        if headers and len(headers) <= MAX_SECTIONS:
            secs = [Section(re.compile(_esc(h), re.I), None) for h in headers]
            st = parse_lines(lines, replace(base, sections=secs, **common))
            if st.opening_cents is None or st.closing_cents is None:
                continue
            printed, absolute, count = [0] * len(secs), [0] * len(secs), [0] * len(secs)
            for t in st.transactions:
                if t.section is not None:
                    printed[t.section] += t.amount_cents
                    absolute[t.section] += abs(t.amount_cents)
                    count[t.section] += 1
            for states in itertools.product(STATES, repeat=len(secs)):
                if any(s != "inactive" and count[k] == 0 for k, s in enumerate(states)) or all(s == "inactive" for s in states):
                    continue
                for invert, kind in itertools.product((False, True), (AccountKind.BANK, AccountKind.CARD)):
                    if invert and "printed" not in states:
                        continue
                    total = 0
                    for k, s in enumerate(states):
                        total += (absolute[k] if s == "in" else -absolute[k] if s == "out"
                                  else (-printed[k] if invert else printed[k]) if s == "printed" else 0)
                    if balanced(kind, st.opening_cents, st.closing_cents, total):
                        agree = sum(s == _guess_state(headers[k], kind) for k, s in enumerate(states))
                        score = (3 if kind is kind_guess else 0) + (1 if idx == -1 else 0) + agree + (0.5 if not invert else 0)
                        sols.append((score, dict(idx=idx, invert=invert, kind=kind, states=states)))
    if not sols:
        return None, 0, False
    best = max(s for s, _ in sols)
    top = [d for s, d in sols if s == best]
    chosen = top[0]
    other_kind = any(d["kind"] is not chosen["kind"] for _, d in sols)
    return chosen, len(top), other_kind


# ---------- rendering ----------

def _render(name: str, cfg: StatementConfig, headers: list[str], states, skip_pats: list[str]) -> str:
    def rx(p: re.Pattern | str) -> str:
        return f"re.compile({_lit(p.pattern if hasattr(p, 'pattern') else p)}, I)"

    lines = [
        f'"""Draft config for {name}, generated by `python -m checksum suggest`. REVIEW before trusting."""',
        "import re", "", "from ..generic import Section, StatementConfig", "from ..models import AccountKind", "",
        "I = re.I", "CONFIG = StatementConfig(",
        f"    institution={name!r},", f"    kind=AccountKind.{cfg.kind.name},",
        f"    detect={rx(cfg.detect)},", f"    period={rx(cfg.period)},",
        f"    opening={rx(cfg.opening)},", f"    closing={rx(cfg.closing)},",
    ]
    if cfg.sections:
        lines.append("    sections=[")
        for s in cfg.sections:
            sign = "+1" if s.sign == 1 else "-1" if s.sign == -1 else "None"
            lines.append(f"        Section({rx(s.header)}, {sign}{'' if s.active else ', active=False'}),")
        lines.append("    ],")
    if skip_pats:
        lines.append(f"    skip=re.compile({_lit('^(?:' + '|'.join(skip_pats) + ')')}, I),")
    lines.append(f"    amount_index={cfg.amount_index},")
    if cfg.invert_printed:
        lines.append("    invert_printed=True,")
    if cfg.use_second_date:
        lines.append("    use_second_date=True,")
    lines.append(")")
    return "\n".join(lines) + "\n"


# ---------- entry point ----------

def suggest_config(lines: list[Line], name: str | None = None) -> Suggestion:
    notes: list[str] = []
    detect_line = _find_detect(lines)
    if detect_line is None:
        notes.append("Could not find an institution name on page 1; edit `detect` by hand.")
    elif re.search(r"\d", detect_line):
        notes.append("The institution line contains digits; make sure `detect` doesn't include an account number.")
    name = name or (detect_line.title() if detect_line else "Unknown institution")
    notes.append("Check that `detect` is specific to this institution AND statement type.")

    period = _find_period(lines)
    opening, closing = _find_balance(lines, OPENING_WORDS), _find_balance(lines, CLOSING_WORDS)
    for label, found in (("statement period", period), ("opening balance", opening), ("closing balance", closing)):
        if found is None:
            notes.append(f"Could not find the {label}; fill in that pattern by hand.")

    text = "\n".join(t for _, _, t in lines)
    kind_guess = AccountKind.CARD if CARD_HINTS.search(text) else AccountKind.BANK
    txn_lines = [t for _, _, t in lines if _is_txn_line(t)]
    two_dates = bool(txn_lines) and sum(bool(TWO_DATES.match(t)) for t in txn_lines) / len(txn_lines) >= 0.5

    base = StatementConfig(
        institution=name, kind=kind_guess,
        detect=re.compile(_esc(detect_line) if detect_line else NEVER, re.I),
        period=re.compile(period or NEVER, re.I),
        opening=re.compile(opening or NEVER, re.I), closing=re.compile(closing or NEVER, re.I),
    )

    chosen, headers, boiler, ties, other_kind = None, [], [], 0, False
    for strategy in ("vocab", "caps"):
        headers = _find_headers(lines, strategy)
        boiler = _boilerplate(lines, headers)
        trial = replace(base, skip=_compile_skip(boiler))
        chosen, ties, other_kind = _search(lines, trial, headers, kind_guess, two_dates)
        if chosen:
            break

    skip_pats = list(boiler)
    if chosen:
        sections = []
        if chosen["states"] is not None:
            for h, s in zip(headers, chosen["states"]):
                sign = {"in": 1, "out": -1}.get(s)
                sections.append(Section(re.compile(_esc(h), re.I), sign, active=(s != "inactive")))
        cfg = replace(base, kind=chosen["kind"], sections=sections, amount_index=chosen["idx"],
                      invert_printed=chosen["invert"], use_second_date=two_dates, skip=_compile_skip(skip_pats))
        if ties > 1:
            notes.append(f"{ties} equally good interpretations tie out; review sections and signs carefully.")
        disagrees = chosen["kind"] is not kind_guess or (
            chosen["states"] is not None
            and any(st != _guess_state(h, chosen["kind"]) for h, st in zip(headers, chosen["states"])))
        if disagrees:
            notes.append("The balances tie out, but the money-in/money-out direction of at least one section (or the "
                         "account type) differs from what keywords suggest. Spot-check signs against the PDF.")
        else:
            notes.append("Balances prove the amounts add up; money-in vs money-out comes from keywords. "
                         "Spot-check one deposit and one purchase against the PDF.")
    else:
        notes.append("No interpretation made the balances tie out. The draft below is only a starting point.")
        cfg = replace(base, sections=[], use_second_date=two_dates, skip=_compile_skip(skip_pats))

    for _ in range(3):  # lines with amounts that aren't transactions (totals, closing balance) -> skip patterns
        stmt = parse_lines(lines, cfg)
        orphans = [u for u in stmt.unparsed if u.kind == "money_orphan"]
        if not orphans:
            break
        for u in orphans:
            pat = _esc(_label_before_money(u.text) or u.text)
            if pat not in skip_pats:
                skip_pats.append(pat)
        cfg = replace(cfg, skip=_compile_skip(skip_pats))
    stmt = parse_lines(lines, cfg)
    report = validate(stmt)
    verified = bool(chosen) and report.ok and bool(stmt.transactions)
    if chosen and not verified:
        notes += [f"Final check failed: {p}" for p in report.problems]
    notes += [f"Review: {w}" for w in report.warnings]
    if skip_pats:
        notes.append("`skip` patterns were generated from repeated page text and lines containing amounts; "
                     "make sure none could match a real transaction.")
    return Suggestion(_render(name, cfg, headers, chosen and chosen["states"], skip_pats), cfg, verified, notes,
                      stmt, report, _slug(name))
