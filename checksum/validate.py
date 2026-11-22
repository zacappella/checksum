"""Statement self-consistency checks. The balance equation is the main one:
a parse that does not tie out to the printed closing balance is rejected."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta

from .models import AccountKind, ParsedStatement
from .money import fmt_cents

DATE_GRACE = timedelta(days=7)  # posting dates can straddle the period edges


@dataclass
class ValidationReport:
    ok: bool
    problems: list[str] = field(default_factory=list)  # hard failures
    warnings: list[str] = field(default_factory=list)
    computed_closing_cents: int | None = None
    difference_cents: int | None = None


def expected_closing(stmt: ParsedStatement) -> int | None:
    if stmt.opening_cents is None:
        return None
    total = sum(t.amount_cents for t in stmt.transactions)
    # Bank: closing = opening + inflows - outflows.
    # Card (balance owed): purchases (negative cash flow) increase it.
    return stmt.opening_cents + total if stmt.kind is AccountKind.BANK else stmt.opening_cents - total


def validate(stmt: ParsedStatement) -> ValidationReport:
    rep = ValidationReport(ok=True)

    if stmt.opening_cents is None:
        rep.problems.append("opening balance not found")
    if stmt.closing_cents is None:
        rep.problems.append("closing balance not found")
    if stmt.period_start is None or stmt.period_end is None:
        rep.problems.append("statement period not found")

    computed = expected_closing(stmt)
    rep.computed_closing_cents = computed
    if computed is not None and stmt.closing_cents is not None:
        rep.difference_cents = stmt.closing_cents - computed
        if rep.difference_cents != 0:
            rep.problems.append(
                f"balance mismatch: statement closing {fmt_cents(stmt.closing_cents)} vs "
                f"computed {fmt_cents(computed)} (off by {fmt_cents(rep.difference_cents)})"
            )

    if stmt.period_start and stmt.period_end:
        lo, hi = stmt.period_start - DATE_GRACE, stmt.period_end + DATE_GRACE
        outside = [t for t in stmt.transactions if not lo <= t.posted <= hi]
        if outside:
            rep.problems.append(f"{len(outside)} transaction(s) dated outside the statement period")

    if not stmt.transactions:
        rep.warnings.append("no transactions parsed")

    for u in stmt.unparsed:
        msg = f"p{u.page} line {u.line_no}: {u.text!r}"
        if u.kind == "date_led":
            rep.problems.append(f"date-led line not parsed: {msg}")
        else:
            rep.warnings.append(f"unconsumed line with an amount: {msg}")

    rep.ok = not rep.problems
    return rep
