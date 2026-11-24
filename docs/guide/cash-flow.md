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
- A merchant you categorize as **Not spending** is left out entirely.

## Saved { #saved }

Moving money to savings isn't spending, but it isn't nothing either: it's **saved**, a figure of its own next to the
net.

- Money moved into one of your **savings accounts** counts as saved, and money taken out of one counts against it.
  Transfers between two savings accounts cancel out. Interest and dividends aren't saving, so they don't count.
- A bank account named like *savings* or *money market* is a savings account unless you say otherwise; set it on the
  account's page (*Edit this account*), for example for a share you use as a sinking fund.
- Money going to savings or investments that aren't imported here (a brokerage, a savings account at another bank)
  counts when its category is *Savings*, *Investment* or similar (*Transfer from savings* counts against it).
- A paycheck deposited straight into a savings account is both money in and saved.

Saved is part of the net (money in minus spending): the rest of the net is what stayed in your everyday accounts.

## The page

- **Tiles** for the chosen month: money in, spending, saved and net, the last two also as a share of money in.
- **Money in and spending by month**: bars for each month with the net as a line; hover for exact values. A month
  marked `*` is *partial*: an account's statements don't cover all of it (accounts averaging under $50 a month of
  spending don't count, so an idle card with a missing statement doesn't flag every month). *Numbers* expands the
  same data as a table, with what was saved each month. The [Year](year.md) page adds it all up.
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
