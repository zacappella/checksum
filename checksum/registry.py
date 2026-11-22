from __future__ import annotations

from pathlib import Path

from .extract import extract_lines, sha256_file
from .generic import StatementConfig, parse_lines
from .institutions import ALL_CONFIGS
from .models import NoParserError, ParsedStatement, ParseError


def detect_config(lines, configs: list[StatementConfig] | None = None) -> StatementConfig:
    configs = ALL_CONFIGS if configs is None else configs
    text = "\n".join(t for _, _, t in lines)
    matches = [c for c in configs if c.detect.search(text)]
    if not matches:
        raise NoParserError("no institution config matches this PDF (try --dump-text to see its layout)")
    if len(matches) > 1:
        raise ParseError(f"ambiguous: matches {[c.institution for c in matches]}")
    return matches[0]


def parse_pdf(path: str | Path, configs: list[StatementConfig] | None = None) -> ParsedStatement:
    lines = extract_lines(path)
    return parse_lines(lines, detect_config(lines, configs), sha256_file(path))
