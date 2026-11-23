"""PDF -> text lines. Local only: pdfplumber, no network, no logging of content."""
from __future__ import annotations

import hashlib
from pathlib import Path

import pdfplumber

Line = tuple[int, int, str]  # (page, line_no, text)


def sha256_file(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def extract_lines(path: str | Path) -> list[Line]:
    out: list[Line] = []
    # We own the file handle so it is closed even when pdfplumber fails partway through a corrupt PDF.
    with open(path, "rb") as fh, pdfplumber.open(fh) as pdf:
        for pno, page in enumerate(pdf.pages, 1):
            for i, line in enumerate((page.extract_text() or "").splitlines(), 1):
                line = line.strip()
                if line:
                    out.append((pno, i, line))
    return out
