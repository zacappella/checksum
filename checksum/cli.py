"""python -m checksum {parse,suggest,serve} ..."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .extract import extract_lines
from .models import NoParserError
from .money import fmt_cents
from .registry import parse_pdf
from .validate import validate


def cmd_parse(a) -> int:
    if a.dump_text:
        for p, n, t in extract_lines(a.pdf):
            print(f"p{p}:{n:03d}  {t}")
        return 0
    try:
        stmt = parse_pdf(a.pdf)
    except NoParserError as e:
        print(f"ERROR: {e}\nTry: python -m checksum suggest {a.pdf}", file=sys.stderr)
        return 2
    rep = validate(stmt)
    print(f"{stmt.institution}: {stmt.period_start} .. {stmt.period_end}")
    print(f"opening {fmt_cents(stmt.opening_cents)}  closing {fmt_cents(stmt.closing_cents)}  "
          f"computed {fmt_cents(rep.computed_closing_cents)}  txns {len(stmt.transactions)}")
    if a.show:
        for t in stmt.transactions:
            print(f"  {t.posted}  {fmt_cents(t.amount_cents):>12}  {t.description}")
    for w in rep.warnings:
        print(f"WARN: {w}")
    for p in rep.problems:
        print(f"FAIL: {p}")
    print("OK: balances tie out" if rep.ok else "REJECTED: do not import this statement")
    return 0 if rep.ok else 1


def cmd_suggest(a) -> int:
    from .institutions import __path__ as inst_path
    from .suggest import suggest_config

    s = suggest_config(extract_lines(a.pdf), a.name)
    status = "VERIFIED: the draft parses this statement and its balances tie out" if s.verified else \
        "UNVERIFIED: the draft does not tie out; treat it as a starting point"
    print(f"# {status} ({len(s.statement.transactions)} transactions)", file=sys.stderr)
    for n in s.notes:
        print(f"# note: {n}", file=sys.stderr)
    if a.install:
        dest = Path(inst_path[0]) / f"local_{s.slug}.py"
        if dest.exists() and not a.force:
            print(f"ERROR: {dest} exists (use --force to overwrite)", file=sys.stderr)
            return 1
        dest.write_text(s.module_text)
        print(f"Installed {dest} (git-ignored; picked up automatically). Re-run `parse` on the PDF to confirm.",
              file=sys.stderr)
    else:
        print(s.module_text, end="")
    return 0 if s.verified else 1


def cmd_serve(a) -> int:
    from .web import run_server

    return run_server(port=a.port, open_browser=not a.no_browser)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="checksum")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("parse", help="parse and validate a statement PDF (exit 0 ok, 1 rejected, 2 no parser)")
    p.add_argument("pdf")
    p.add_argument("--show", action="store_true", help="print parsed transactions")
    p.add_argument("--dump-text", action="store_true", help="print extracted lines")
    p.set_defaults(fn=cmd_parse)

    p = sub.add_parser("suggest", help="draft an institution config from a statement PDF")
    p.add_argument("pdf")
    p.add_argument("--name", help="institution name (default: guessed from the PDF)")
    p.add_argument("--install", action="store_true", help="write checksum/institutions/local_<name>.py")
    p.add_argument("--force", action="store_true", help="overwrite an existing local config")
    p.set_defaults(fn=cmd_suggest)

    p = sub.add_parser("serve", help="run the local web UI (127.0.0.1 only)")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-browser", action="store_true", help="don't open a browser; just print the URL")
    p.set_defaults(fn=cmd_serve)

    a = ap.parse_args(argv)
    return a.fn(a)
