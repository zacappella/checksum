# Cash flow

Money in and money out, month by month, from your statements.

![Cash flow](../assets/screenshots/cashflow.png#only-light)
![Cash flow](../assets/screenshots/cashflow-dark.png#only-dark)

## What counts

- **Money moving between your own accounts isn't counted**: card payments, transfers to savings, a charge and its
  refund. A card purchase counts once, when you make it, not again when the card is paid.
- **Negative amounts are spending.** Positive amounts are **income** on a bank account and a **refund** on a card (a
  refund reduces spending in its category).
- **Dividends** (by default) and anything matching your [ignore patterns](../reference/configuration.md#reconcile)
  are left out.
- A merchant you categorize as **Not spending** (for example money sent to an investment account) is left out entirely.

## The page

- **Tiles** for the chosen month: money in, spending, net, and the share of income kept.
- **Money in and spending by month**: bars for each month with the net as a line; hover for exact values. A month
  marked `*` is *partial*: an account's statements don't cover all of it (accounts averaging under $50 a month of
  spending don't count, so an idle card with a missing statement doesn't flag every month). *Numbers* expands the
  same data as a table.
- **Where the month's money went**: spending by category, its share of the month, and the **typical** amount (the
  median of earlier months that are well categorized).
- **Give these merchants a category**: the biggest uncategorized merchants of the last three months, each with a box
  to set its category. The choice applies to every past and future charge from that merchant. To categorize a single
  charge or merge duplicate labels, use [Categories](categories.md).
- **Largest transactions** of the month, with recurring charges shown by the name you gave them.
- **Balances over time**: cash in bank accounts, what's owed on cards, and the difference, from each statement's
  closing balance.

## Months in progress

A month no statement covers yet (normally the current one) uses your **spending log** instead: money in, spending and
the category breakdown come from its rows (labels normalized as on [Categories](categories.md)), the chart labels it `(log)`, a note says so, and the list of largest
transactions shows the largest spreadsheet entries. It isn't flagged as partial. When its statements are imported, the
month switches to statement data by itself. Refund rows (a category containing "refund") reduce spending; rows in
*Not spending* categories such as Savings are left out.

## Where categories come from

In order of priority: a category you set on the charge, then on its merchant, the matched spending-log row's, one
learned from the same merchant, a rule recognizing the description, otherwise **Uncategorized**. Spelling variants of
a label count as one category. The details, and how to merge labels, are on [Categories](categories.md).

So the better your spending log reconciles, the better the categories, and syncing more months of the log improves older
months too.
