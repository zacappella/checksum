# Checksum

Local-first personal finance verifier. Current module: local-only PDF statement parser. See ROADMAP.md for status.

Parses bank/card statement PDFs into signed integer-cent transactions and
**rejects any parse that doesn't tie out to the statement's printed balances**.

    python -m checksum statement.pdf --show     # parse + validate (exit 0 ok, 1 rejected, 2 no parser)
    python -m checksum statement.pdf --dump-text  # see extracted lines, to write a new config
    python -m unittest discover -s tests -t .     # run tests

## Conventions
- `amount_cents` is signed cash flow: negative = money out / purchase, positive = money in / payment / refund.
- Bank: closing = opening + sum(amount). Card (balance owed): closing = opening - sum(amount).
- Hard failures (reject): balance mismatch, missing balances/period, date outside period,
  date-led line that couldn't be parsed. Warnings: other lines containing an amount that were skipped.

## Adding an institution
1. `--dump-text` on a statement; redact into a synthetic fixture (never commit real statements).
2. Copy `institutions/acme_checking.py`, adjust regexes/sections/sign conventions, register in `institutions/__init__.py`.
3. Run it. Add `skip` patterns for totals/footers until warnings are clean, and let the balance check judge.

## Setup
    python3 -m venv .venv && source .venv/bin/activate
    pip install -e ".[dev]"
    python -m unittest discover -s tests -t .

## Data safety
Real statements, exports, databases, and credentials are git-ignored (see `.gitignore`).
Keep them outside the repo and never use real data in tests or fixtures.
