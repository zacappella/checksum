from __future__ import annotations

from pathlib import Path

from .extract import extract_lines, sha256_file
from .generic import _DATE_LINE, StatementConfig, claim_pages, parse_document
from .money import MONEY_RE
from .institutions import ALL_CONFIGS
from .models import NoParserError, ParsedStatement, ParseError


def detect_configs(lines, configs: list[StatementConfig] | None = None) -> list[StatementConfig]:
    """Every config that applies to this PDF. Several may (one PDF holding e.g. a card and a share statement),
    as long as they claim different pages; two configs reading the same page is ambiguous."""
    configs = ALL_CONFIGS if configs is None else configs
    text = "\n".join(t for _, _, t in lines)
    matches = [c for c in configs if c.detect.search(text)]
    if not matches:
        raise NoParserError("no institution config matches this PDF (try --dump-text to see its layout)")
    owner: dict[int, str] = {}
    claimed = []
    for c in matches:
        pages = {p for p, _, _ in claim_pages(lines, c)}
        clash = sorted(p for p in pages if p in owner)
        if clash:
            raise ParseError(f"ambiguous: page {clash[0]} matches both {owner[clash[0]]!r} and {c.institution!r}")
        owner.update(dict.fromkeys(pages, c.institution))
        if pages:
            claimed.append((min(pages), c))
    if not claimed:
        raise NoParserError("an institution config matches this PDF but none of its pages")
    # Fail closed: a page that looks like it lists transactions but that no config reads would silently drop
    # whole accounts from the import.
    orphans = sorted({p for p, _, t in lines if p not in owner and _DATE_LINE.match(t) and MONEY_RE.search(t)})
    if orphans:
        raise ParseError(f"page(s) {', '.join(map(str, orphans))} look like they list transactions, but no institution "
                         "config reads them (check the configs' `pages` patterns)")
    return [c for _, c in sorted(claimed, key=lambda pc: pc[0])]  # page order


def detect_config(lines, configs: list[StatementConfig] | None = None) -> StatementConfig:
    found = detect_configs(lines, configs)
    if len(found) > 1:
        raise ParseError(f"this PDF holds several statements ({[c.institution for c in found]})")
    return found[0]


def parse_all(lines, configs: list[StatementConfig] | None = None, sha: str = "") -> list[ParsedStatement]:
    """One statement per account in the PDF, in page order."""
    return [s for c in detect_configs(lines, configs) for s in parse_document(lines, c, sha)]


def parse_pdf_all(path: str | Path, configs: list[StatementConfig] | None = None) -> list[ParsedStatement]:
    lines = extract_lines(path)
    return parse_all(lines, configs, sha256_file(path))


def parse_pdf(path: str | Path, configs: list[StatementConfig] | None = None) -> ParsedStatement:
    """The PDF's only statement; raises ParseError if it holds several (use parse_pdf_all)."""
    stmts = parse_pdf_all(path, configs)
    if len(stmts) != 1:
        raise ParseError(f"this PDF holds {len(stmts)} account statements; use parse_pdf_all")
    return stmts[0]
