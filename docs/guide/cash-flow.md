# Cash flow

Money in and money out, from your statements, for one month or a whole year. The **Month | Year** switch at the top
changes the view; the arrows next to it step to the previous or next month (or year), and the menu jumps to any of
them.

![Cash flow, one month](../assets/screenshots/cashflow.png#only-light)
![Cash flow, one month](../assets/screenshots/cashflow-dark.png#only-dark)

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

## Month and year views { #views }

Both views have the same layout, so a month and a year read the same way:

1. **Tiles**: money in, spending (in the year view, with the monthly average), saved (with its share of money in) or
   overspent, and how much of it moved into savings. Click *money in* or *spending* to jump to its categories.
2. **The chart**: money in, spending and money moved into savings as bars, with what was saved as a line; hover for
   exact values. The month view shows the 12 months up to the chosen one, highlighted; the year view shows that
   year's months, with the table of figures (and a total row) right under it. In the month view the same table is
   under *Show as a table*. A month marked `*` is *partial*: an account's statements don't cover all of it (accounts
   averaging under $50 a month of spending don't count, so an idle card with a missing statement doesn't flag every
   month).
3. **Where the money went**: spending by category and its share. The month view adds the **typical** amount (the
   median of earlier months that are well categorized); the year view adds the total divided by the number of
   months, and how many months the category appears in. Refunds reduce their category, so a category can be slightly
   negative. Once categories are in [buckets](categories.md#buckets), a bar above the list shows how the spending
   splits between them (Essential, Non-essential, ...), and each category, its charges and the month's largest
   transactions are marked with their bucket's color.
4. **Money in by category**: salary, refunds to a bank account, reimbursements and so on.

Every category in 3 and 4 opens to the charges behind it ([below](#charges)).

Only in the month view:

- **Give these merchants a category**: the biggest uncategorized merchants of the last three months, each with a box
  to set its category. The choice applies to every past and future charge from that merchant. To categorize a single
  charge or merge duplicate labels, use [Categories](categories.md).
- **Largest transactions** of the month, with recurring charges shown by the name you gave them.
- **Balances over time**: cash in bank accounts, what's owed on cards, and the difference, from each statement's
  closing balance.

Switching keeps your place: from a month, *Year* opens that month's year; from a year, *Month* opens the year's latest
month. The year view of the current year is the year so far.

![Cash flow, one year](../assets/screenshots/cashflow-year.png#only-light)
![Cash flow, one year](../assets/screenshots/cashflow-year-dark.png#only-dark)

## Checking a category's charges { #charges }

Click a category to open the charges in it for the month or year: date, description (with the name you gave a
recurring charge, and the spreadsheet vendor it was matched to), account, amount, and where its category came from
(*spending log*, *learned*, *rule*, *set for the merchant*, *set on this charge*). The entries add up to the
category's total.

Under each description is the **merchant** the charge is grouped under (the description without card-network
prefixes and store numbers, e.g. *Corner Cafe*), how many transactions that merchant has in all your data, and, when
they're not all in one category, how they're split ("12 transactions in 2 categories: Dining 10, Groceries 2"). That
tells you whether fixing the whole merchant is right.

If a charge is in the wrong category, type the right one (your categories are suggested) and choose:

- **This one** to change just that charge;
- **Merchant (n)** to change all *n* transactions from that merchant, and future ones. A merchant's category
  applies to money in and money out alike (a payment app you both pay and receive from), and the count includes both.

A deposit that's really money moving between your own accounts can be changed to *Not spending*. The page reloads
with the same category open. A month in progress lists its spreadsheet rows instead (marked *Spending log*); change
those in the spreadsheet, since there's no statement transaction yet.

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
