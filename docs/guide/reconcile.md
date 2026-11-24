# Reconcile

Reconcile checks the spending log against the statements, month by month. **The statements are the truth**: every
spreadsheet row should match a bank or card transaction, and every transaction should be in the sheet unless it's money
moving between your own accounts.

![Reconcile, October](../assets/screenshots/reconcile.png#only-light)
![Reconcile, October](../assets/screenshots/reconcile-dark.png#only-dark)

## What you see

The tiles count, for the chosen month:

| Tile | Meaning |
|---|---|
| matched | Sheet rows matched to a transaction (including split charges) |
| amount differs | Same vendor and date, different amount |
| only in statements | A transaction no sheet row accounts for |
| only in the sheet | A sheet row with no matching transaction |
| transfers & set aside | Transactions not expected in the sheet |

Below them are the **findings** to review, grouped by kind, then two collapsed lists: **Matched** (each sheet row with
the transaction and account it matched, which also tells you which account paid) and **Transfers and other
transactions set aside** (with the reason for each).

## Kinds of findings

Amount differs
:   The same vendor around the same date, but a different amount: a tip added later, a bill that changed, or a typo.
    Shown with the difference.

    ![Amount differs](../assets/screenshots/reconcile-amount.png#only-light)
    ![Amount differs](../assets/screenshots/reconcile-amount-dark.png#only-dark)

In a statement, not in the sheet
:   Spending (or money in) that was never logged. Usually the most useful finding.

In the sheet, not in any statement
:   A typo in the amount or date, a cash purchase, or something paid from an account that isn't imported.

## Months without a spending log

Only months with a spending-log tab are reconciled. Months that have statements but no tab (before you started logging,
or a month you skipped) are listed as *not tracked* under the tiles; they aren't errors, and they still count on every
other page. With no spending log at all, Reconcile just explains what it needs.

## Months in progress { #in-progress }

The current month never has statements yet, so checking it would turn every spreadsheet row into an "only in the sheet"
finding. Instead, a month is **in progress** when it ends after the date that statements for *all* your regularly
used accounts have reached. That's the earliest of their latest statements, since a spreadsheet row could belong to
any of them. (One account's statement running further, say a partner's account that closes mid-month, doesn't make
the others' rows checkable. A card you rarely use, under $50 a month on average, which may skip statements, doesn't
hold the date back.) In a month in progress:

- spreadsheet rows dated after that date (and *Monthly* rows in that month) are **waiting for statements**, listed in
  their own collapsed section, and aren't findings: they don't count on the Overview either;
- rows that match a transaction in any statement are matched as usual (so an account whose statement runs further
  already gets its rows matched), and unmatched rows on or before that date are findings as usual;
- once the month's statements are imported, the rows are matched like any other month. Nothing is stored in between,
  so there's nothing to switch over.

![A month in progress](../assets/screenshots/reconcile-in-progress.png#only-light)
![A month in progress](../assets/screenshots/reconcile-in-progress-dark.png#only-dark)

## Deciding on findings

- **Not an issue**: hide it for good (optional note).
- **Other account**: one click for "paid from an account that isn't imported" (sheet-only findings).
- **Needs fixing**: keep it on the list; when the underlying problem disappears (you fixed the sheet and synced), it
  moves to *Fixed since you flagged them*.
- **Undo** reopens it.

Decisions are stored by a fingerprint of the rows involved, so they survive re-syncs. The Overview shows how many
findings each month still has open.

## What gets matched, briefly

- **Exact matches** first: same sign and amount; the bank date may be up to 2 days before or 6 days after the sheet
  date (purchases post a little later). `Monthly` rows match anywhere in their month, preferring charges inside it.
  All synced months are matched together, so one charge is never used by two months, and each row gets its closest
  charge.
- **Split charges**: one sheet row can match 2 or 3 charges on the same account from the same merchant that add up to
  it exactly (card networks sometimes split a purchase).
- **Amount differs**: same vendor words, in the date window, amount within 30% and $50.
- **Set aside** (not expected in the sheet): two opposite amounts in two of your accounts within 4 days (a card
  payment seen from both sides, a transfer to savings); a charge and its refund on the same account, unless the charge
  itself is in the sheet (then the refund should be too); and descriptions matching the
  [transfer and ignore patterns](../reference/configuration.md#reconcile). A sheet row that records a transfer still
  matches it.

The full rules are in [How the numbers are made](../development/algorithms.md#reconciliation).
