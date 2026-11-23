"""Framework-independent statement analysis used by the web UI (and easy to test on its own)."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..extract import extract_lines, sha256_file
from ..models import NoParserError, ParsedStatement, ParseError
from ..registry import parse_all
from ..suggest import Suggestion, suggest_config
from ..validate import ValidationReport, validate

Line = tuple[int, int, str]


@dataclass
class Part:
    """One account's statement within the PDF."""
    statement: ParsedStatement
    report: ValidationReport
    money_in: int = 0
    money_out: int = 0

    @property
    def title(self) -> str:
        s = self.statement
        return f"{s.institution}: {s.account_label}" if s.account_label else s.institution


@dataclass
class Analysis:
    status: str  # "ok" (every part ties out) | "mixed" (some do) | "rejected" (none) | "no_parser" | "error"
    message: str | None = None
    parts: list[Part] = field(default_factory=list)
    suggestion: Suggestion | None = None
    lines: list[Line] = field(default_factory=list)
    marks: dict[tuple[int, int], str] = field(default_factory=dict)  # (page, line) -> txn|unparsed|orphan

    # Single-statement conveniences (the first part).
    @property
    def statement(self) -> ParsedStatement | None:
        return self.parts[0].statement if self.parts else None

    @property
    def report(self) -> ValidationReport | None:
        return self.parts[0].report if self.parts else None

    @property
    def money_in(self) -> int:
        return self.parts[0].money_in if self.parts else 0

    @property
    def money_out(self) -> int:
        return self.parts[0].money_out if self.parts else 0


def make_part(stmt: ParsedStatement, report: ValidationReport | None = None) -> Part:
    mi, mo = totals(stmt)
    return Part(stmt, report or validate(stmt), mi, mo)


def _friendly(exc: Exception) -> str:
    name = type(exc).__name__
    if "Password" in name:
        return "This PDF is password-protected. Remove the protection and try again."
    return f"This file could not be read as a PDF ({name}); it may be damaged."


def totals(stmt: ParsedStatement) -> tuple[int, int]:
    return (sum(t.amount_cents for t in stmt.transactions if t.amount_cents > 0),
            -sum(t.amount_cents for t in stmt.transactions if t.amount_cents < 0))


def analyze_pdf_file(path: Path) -> Analysis:
    try:
        lines = extract_lines(path)
    except Exception as e:  # corrupt / encrypted / not really a PDF
        return Analysis("error", _friendly(e))
    if not lines:
        return Analysis("error", "No text could be extracted. This looks like a scanned image; OCR is not supported yet.")
    try:
        stmts = parse_all(lines, sha=sha256_file(path))
    except NoParserError:
        sug = suggest_config(lines)
        return Analysis("no_parser", "No institution config matches this statement yet.", lines=lines, suggestion=sug,
                        parts=[make_part(sug.statement, sug.report)])
    except ParseError as e:
        return Analysis("error", str(e), lines=lines)
    parts = [make_part(s) for s in stmts]
    marks: dict[tuple[int, int], str] = {}
    for s in stmts:
        marks.update({(t.page, t.line_no): "txn" for t in s.transactions})
        marks.update({(u.page, u.line_no): "unparsed" if u.kind == "date_led" else "orphan" for u in s.unparsed})
    n_ok = sum(p.report.ok for p in parts)
    status = "ok" if n_ok == len(parts) else "mixed" if n_ok else "rejected"
    return Analysis(status, parts=parts, lines=lines, marks=marks)
