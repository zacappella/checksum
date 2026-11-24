# How the numbers are made

The rules behind each figure, with the thresholds as they are in the code. If you change a rule, update this page.

## Statement validation

For a bank account, `closing = opening + Σ transactions`; for a card, `closing = opening − Σ transactions` (purchases
are negative cash flow and increase the balance owed). The difference must be exactly zero. Transactions dated more than
7 days outside the statement period, and date-led lines that couldn't be parsed, also reject the statement.

**Continuity** between an account's consecutive statements: a gap of more than 4 days suggests a missing statement; a
closing balance that differs from the next opening balance is flagged.

## Reconciliation { #reconciliation }

All synced spending-log months are matched together against the transactions around them (15 days either side).

1. **Set aside** what isn't expected in the sheet (it can still match a sheet row that records it):
    - descriptions matching `ignore_patterns` (dividends by default);
    - **transfer pairs**: a positive and a negative amount of the same size in two different accounts within 4 days
      (closest first);
    - **reversals**: the same on one account, when the descriptions share a merchant word; if one side ends up matched
      to a sheet row, the other side becomes a finding (a logged purchase needs its refund logged too);
    - descriptions matching `transfer_patterns`.
2. **Exact**: same amount and sign. The window is bank date minus sheet date from −2 to +6 days; for `Monthly` rows,
   anywhere in the row's month (cost 0) or up to 5 days outside it (cost = days outside). All candidate pairs are
   sorted by cost (preferring transactions that aren't set aside) and assigned greedily, each row and transaction at
   most once.
3. **Split**: an unmatched row against 2 or 3 unmatched charges on one account, in the window, sharing a merchant word,
   summing exactly to the row.
4. **Amount differs**: an unmatched row and transaction with the same sign, in the window, sharing a vendor word of 3+
   letters, differing by at most $50 and 30%.
5. Leftovers become findings: *in the sheet, not in any statement* (per sheet month) and *in a statement, not in the
   sheet* (per posting month, only for months with a synced tab).

**Months in progress.** `covered_until` is the latest `period_end` of any imported statement. A month ending after it is
*in progress*; an unmatched sheet row dated after it (a Monthly row: in a month ending after it) goes to the month's
*waiting* list instead of becoming a finding.

Findings are identified by a fingerprint of the rows involved (sheet rows by tab and content hash, transactions by
account and row hash).

## Spending model

- Transactions set aside by the rules above (plus merchants categorized *Not spending*, *Transfer*, *Savings* and
  similar) are excluded.
- Negative amounts are spending; positive amounts are income on a bank account and refunds on a card.
- **Category** priority: yours (per merchant) > the matched sheet row's > learned (the most common category among the
  merchant's sheet-matched transactions) > Uncategorized. Positive amounts with no category are *Income*.
- **Merchant key**: the description with leading `ACH`/`POS`/`Debit` and similar words and payment-processor prefixes
  (`SQ *`, `TST*`, ...) removed, then the first two words (store codes with more digits than letters dropped).
- **Partial month**: an account with statements whose periods don't cover every day of the month, counting only
  accounts that average at least $50 of spending a month.
- **Coverage**: the share of a month's spending that has a category.
- **Typical**: the median of up to 6 earlier months that have some spending, at least 70% coverage, and aren't
  provisional.
- **Provisional (in-progress) months**: a spending-log month ending after `covered_until`. Its figures come from the
  sheet rows: positive rows are income unless the category contains "refund" (then they reduce spending), negative rows
  are spending in the row's category, and *Not spending* categories are skipped. It's never marked partial.

## Recurring charges

Per merchant, charges are grouped by amount (sorted, a new group whenever an amount is more than 15% above the previous
one). A group is recurring when it has:

- charges in at least 3 different months, and no more than 1.5 charges per month;
- a median gap of 24 to 38 days between the first charges of each month;
- at least 66% of month-to-month steps within 3%.

A merchant whose charges outside recurring groups average more than 1.5 a month is a store, not a biller, and has no
recurring charges. *Previous* is the last amount different from the latest; **price up** when the latest is 1% to 50%
higher (and at least $0.50) and the previous was within 15% of typical. **Stopped?** when the next expected date is more
than 10 days before the latest transaction in the data. Names attach to the same merchant with a usual amount within 15%
of the amount it was named at.

## Insights

| Insight | Rule | Yearly estimate |
|---|---|---|
| Annual fee | Description matches an annual-fee pattern | The fee |
| Other fees | Wire, late, overdraft, NSF, foreign transaction, service, maintenance, ATM fees; interest or finance charges | Total × 12 ÷ months of data |
| Price up | A recurring charge with *price up* | Increase × 12 |
| Spike | Latest month ≥ 130% of typical and ≥ $50 above it; typical > 0 from ≥ 2 months | None |
| Habit | ≥ 6 purchases under $25 at one merchant in the last 90 days | Half of the 90-day total × 365 ÷ 90 |
| Recurring | Recurring charges under $100 a month, excluding loans, mortgage, rent, utilities, insurance | None |
| Uncategorized | Any uncategorized spending | None |

Insight fingerprints come from their kind and subject (merchant, category, month), so a dismissal sticks until the
underlying situation changes.
