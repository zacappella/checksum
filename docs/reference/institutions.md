# Institution configs

An **institution config** tells Checksum how to read one bank's statement layout. Configs are small Python files that
declare regular expressions; there's no per-bank parsing code.

- Real configs go in `checksum/institutions/local_<name>.py`. Files named `local_*.py` are **git-ignored** (they reveal
  which banks you use), so back them up yourself.
- Every module in `checksum/institutions/` that defines `CONFIG` (or `CONFIGS`, a list) is loaded automatically; a
  broken file is reported on the Import page instead of stopping the app.
- Worked examples live in `tests/example_institutions/` (used by the tests, never loaded by the app):
  `acme_checking.py` (a bank with sections), `example_card.py` (a card spanning December and January) and
  `example_credit_union.py` (a card plus a share statement with sub-accounts, in one PDF).

The quickest start is a draft: `python -m checksum suggest statement.pdf --install`. Then adjust it by hand, checking
with `python -m checksum parse statement.pdf --show` and `--dump-text`.

## Fields

```python
import re
from ..generic import Section, StatementConfig
from ..models import AccountKind

M = r"-?\$?(?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2}"  # one money amount

CONFIG = StatementConfig(
    institution="Maple Credit Union",           # the name accounts are matched on
    kind=AccountKind.BANK,                      # BANK or CARD
    detect=re.compile(r"MAPLE CREDIT UNION"),   # text only this bank's statements contain
    period=re.compile(r"Statement Period: (?P<start>\S+) to (?P<end>\S+)"),
    opening=re.compile(rf"Beginning Balance (?P<amt>{M})"),
    closing=re.compile(rf"Ending Balance (?P<amt>{M})"),
)
```

| Field | Meaning |
|---|---|
| `institution` | Name shown everywhere and used to match accounts |
| `kind` | `BANK` (balance is money you have) or `CARD` (balance is money owed) |
| `detect` | Regex searched in the whole text; decides whether this config applies |
| `period` | Regex with named groups `start` and `end`, or `end` and `days` (closing date plus cycle length). The start may omit the year ("Jun 1 — Jun 30, 2026") |
| `opening`, `closing` | Regexes with a named group `amt` |
| `sections` | `Section(header_regex, sign, active=True, in_period_only=False)`: lines after a matching header are money in (`+1`), out (`-1`), or as printed (`None`); `active=False` ignores lines until the next header (summary tables). `in_period_only=True` keeps only rows dated inside the statement period (and ignores the lines under the others): for tables that list the same items every month, such as purchases financed in installments, which count once, in the month they were made. With sections, lines before the first header are ignored |
| `skip` | Regex for lines to ignore (page headers, totals) |
| `amount_index` | Which money token on a line is the amount: `-1` (last), `-2` when a running balance follows, `0` when the amount comes first |
| `description_after_amount` | For `date  amount  description` layouts: the description is the text after the amount |
| `trim` | Regex removed from every line before anything else, e.g. text from a side column that the PDF mixes into transaction lines ("There were 12 deposits totaling ...") |
| `dated_at_end` | Regex for undated lines, in any section (even an inactive one), that are transactions dated on the statement's last day, e.g. `Interest charge $12.34`; amounts of $0.00 are skipped |
| `invert_printed` | For cards: a printed positive amount means money out |
| `use_second_date` | For two-date lines (transaction and posting dates): use the second |
| `undated` | Regex for undated lines that are transactions dated like the line above (e.g. a cashback clawback printed under a return) |
| `pages` | Regex: only pages whose text matches belong to this config (for PDFs holding several documents) |
| `segment` | Regex starting each account within the pages, with named groups `name` and optional `key` (the sub-account ID) |

## Several documents in one PDF

A file can define `CONFIGS = [CARD, SHARES]`. Each config claims its pages with `pages`; two configs claiming the same
page is an error. Within its pages, `segment` splits a share statement into accounts (`CHECKING ID 0001`, `SAVINGS ID
0002`, ...), each with its own opening and closing balance; the period is read once for all of them. If a page lists
transactions but no config claims it, the whole PDF is rejected, so an account can't be silently dropped.

## How a line becomes a transaction

1. `trim` is removed from the line; lines matching `skip` are ignored; a line matching a section header switches
   section; a line matching `dated_at_end` becomes a transaction on the period's last day.
2. A line starting with a date (`MM/DD`, optionally a second date) and containing a money token is a transaction:
   the amount is the token at `amount_index`, the description is the text before the first token (after the amount
   with `description_after_amount`). A money token has exactly two decimals, with or without a `$`, thousands
   separators or a leading zero (`.32`); negatives are written `-12.34`, `12.34-` or `(12.34)`.
3. A line with an amount but no date is reported as *contains an amount but was skipped* (a warning); a date-led line
   that can't be parsed is an error that rejects the statement.
4. Other lines continue the previous transaction's description (multi-line merchants).
5. Dates without a year get the year that places them inside the statement period (December/January statements).

The statement is then validated: opening balance plus the transactions must equal the closing balance (for cards,
purchases increase the balance owed).
