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

**Saved** is money in minus spending: everything left over in the month, wherever it ended up. A month where
spending was more than money in is **overspent** instead. Transfers between your own accounts are neither, so moving
money to savings doesn't change what you saved; it changes *where* it is.

The fourth tile shows where it went:

- **Moved into savings**: money moved into your **savings accounts**, less money taken out of them (*taken out of
  savings* when more came out). Transfers between two savings accounts cancel out; interest and dividends don't count.
- **Everyday accounts**: the rest of what you saved, the change left in checking and similar accounts. It's negative
  when you moved more into savings than you had left over: saved $412.27 with $1,100.00 moved into savings means
  everyday accounts went down $687.73.

Which accounts are savings accounts, and what else counts as moved into savings:

- A bank account named like *savings* or *money market* is a savings account unless you say otherwise; set it on the
  account's page (*Edit this account*), for example for a share you use as a sinking fund.
- Money going to savings or investments that aren't imported here (a brokerage, a savings account at another bank)
  counts when its category is *Savings*, *Investment* or similar (*Transfer from savings* counts against it).
- A paycheck deposited straight into a savings account is money in, and moved into savings.

## The page

- **Tiles** for the chosen month: money in, spending, saved (with its share of money in) or overspent, and how much
  of it moved into savings.
- **Money in and spending by month**: bars for each month with what was saved as a line; hover for exact values. A month
  marked `*` is *partial*: an account's statements don't cover all of it (accounts averaging under $50 a month of
  spending don't count, so an idle card with a missing statement doesn't flag every month). *Show as a table*, under
  the chart, lists the same figures for each month (money in, spending, saved, moved into savings, and any note), with
  each month linking to its page. The [Year](year.md) page adds it all up.
- **Where the month's money went**: spending by category, its share of the month, and the **typical** amount (the
  median of earlier months that are well categorized). **Click a category** to see the month's charges in it and fix
  any in the wrong category (*This one* or *Merchant (n)*), exactly as on the [Year](year.md#checking-a-categorys-charges)
  page; the page comes back with the category open. A month in progress lists its spreadsheet rows instead.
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
