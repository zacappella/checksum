"""python -m checksum statement.pdf [--dump-text] [--show]"""
import argparse
import sys

from .extract import extract_lines
from .money import fmt_cents
from .registry import parse_pdf
from .models import NoParserError
from .validate import validate


def main() -> int:
    ap = argparse.ArgumentParser(prog="checksum")
    ap.add_argument("pdf")
    ap.add_argument("--dump-text", action="store_true", help="print extracted lines (to design a new config)")
    ap.add_argument("--show", action="store_true", help="print parsed transactions")
    a = ap.parse_args()

    if a.dump_text:
        for p, n, t in extract_lines(a.pdf):
            print(f"p{p}:{n:03d}  {t}")
        return 0
    try:
        stmt = parse_pdf(a.pdf)
    except NoParserError as e:
        print(f"ERROR: {e}", file=sys.stderr)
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


sys.exit(main())
