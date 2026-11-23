"""Framework-independent statement analysis used by the web UI (and easy to test on its own)."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..extract import extract_lines, sha256_file
from ..generic import parse_lines
from ..models import NoParserError, ParsedStatement, ParseError
from ..registry import detect_config
from ..suggest import Suggestion, suggest_config
from ..validate import ValidationReport, validate

Line = tuple[int, int, str]


@dataclass
class Analysis:
    status: str  # "ok" | "rejected" | "no_parser" | "error"
    message: str | None = None
    statement: ParsedStatement | None = None
    report: ValidationReport | None = None
    suggestion: Suggestion | None = None
    lines: list[Line] = field(default_factory=list)
    marks: dict[tuple[int, int], str] = field(default_factory=dict)  # (page, line) -> txn|unparsed|orphan
    money_in: int = 0
    money_out: int = 0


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
        cfg = detect_config(lines)
    except NoParserError:
        sug = suggest_config(lines)
        a = Analysis("no_parser", "No institution config matches this statement yet.", lines=lines, suggestion=sug,
                     statement=sug.statement, report=sug.report)
        a.money_in, a.money_out = totals(sug.statement)
        return a
    except ParseError as e:
        return Analysis("error", str(e), lines=lines)
    try:
        stmt = parse_lines(lines, cfg, sha256_file(path))
    except ParseError as e:
        return Analysis("error", str(e), lines=lines)
    rep = validate(stmt)
    marks = {(t.page, t.line_no): "txn" for t in stmt.transactions}
    marks.update({(u.page, u.line_no): "unparsed" if u.kind == "date_led" else "orphan" for u in stmt.unparsed})
    a = Analysis("ok" if rep.ok else "rejected", statement=stmt, report=rep, lines=lines, marks=marks)
    a.money_in, a.money_out = totals(stmt)
    return a
