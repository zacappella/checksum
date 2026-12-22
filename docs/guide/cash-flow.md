# Cash flow

Money in and money out, from your statements, for one month, a year, or any range of months over several years. The
**Month | Year | Range** switch at the top changes the view; in the month and year views, the arrows next to it step to
the previous or next month (or year), and the menu jumps to any of them.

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

### Apple Cash { #apple-cash }

Money you send between two of your imported accounts with Apple Cash is left out like any other transfer when the same
amount leaves one and reaches the other within four days. An **instant transfer** arrives less Apple's fee (1.7%, at
least $0.25 and at most $25; 1.5% up to $15 before February 18, 2026), so a deposit short by that fee counts as the
same transfer. Only the fee is spending: send $400.00, receive $393.20, and $6.80 is listed under *Fees*.

Anything else sent with Apple Cash is an ordinary payment, and a deposit with no match is money in until you label it.
When you label one side *Transfer* (or *Not spending*) and a line in another account looks like the other side (within
four days and 5%), Checksum shows it under **Other side of a transfer?** on
[Categories](categories.md#other-side). It isn't changed until you say so.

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

## Saved vs your balances { #balances }

*Saved* is a flow, not a balance, so it rarely equals how much more money you have. This box, under the chart, shows
how it turns into the change in your balances for the month or year:

| Line | What it is |
|---|---|
| Saved | Money in minus spending |
| Interest and dividends | Growth on your accounts, which isn't counted as money in |
| To or from accounts that aren't imported | Money set aside (categorized *Not spending* or *Transfer*, or a card payment recognized by its description) whose other side isn't in an imported account. It left your accounts without counting as spending. Highlighted, with the details listed under the box |
| Transfers that cross the month's (or year's) edge | Money moved between two of your accounts where the other side lands in another period |
| **Change in what you have** | Bank balances minus what's owed on cards, split into the two |

The lines always add up exactly, since every transaction is either counted or set aside. Two common reasons the
change in what you have is lower than *Saved*: paying off card balances from purchases made before the period (counted
as spending when they were made, so the payment isn't spending now), and money sent to accounts that aren't imported.
If something in the list was really spending (paying people, a loan payment, a card whose purchases you don't
import), give it a real category right there: each charge is listed with **This one** and **Merchant (n)**, as in the
category lists. *Not spending* and *Transfer* fit only money moved to your own accounts elsewhere. A category you set
also wins over a payment recognized only by its description (a "card payment" that was really a loan payment), but
not over a transfer matched between two of your own imported accounts.

Months without statements yet are left out of this box, since their figures come from your spending log.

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
month. The year view of the current year is the year so far. The month view's categories also show the **same month
last year**.

![Cash flow, one year](../assets/screenshots/cashflow-year.png#only-light)
![Cash flow, one year](../assets/screenshots/cashflow-year-dark.png#only-dark)

## Several years: the Range view { #range }

*Range* adds up any run of months: **12 months** (the last 12, so always a full year), **24 months**, **5 years**,
**All**, or any *from* and *to* month. Everything works as in the other views (tiles, categories that open to their
charges, money in, Saved vs your balances), with spending also shown per month on average.

- **Grouping**: the chart and its table go *by month* up to 24 months and *by year* beyond that; switch between
  *Month*, *Quarter* and *Year* above the chart. A year or quarter only partly covered says so (*2021 Dec*,
  *2026 Jan-Nov*).
- **12-month average**: grouped by month, a dashed line shows the average monthly spending over the 12 months up to
  each one. It smooths out the seasons (holidays, insurance, power bills), so it's the honest long-term trend.
- Accounts that started part-way through the range are named under the heading.

![Cash flow, five years](../assets/screenshots/cashflow-range.png#only-light)
![Cash flow, five years](../assets/screenshots/cashflow-range-dark.png#only-dark)

## Year by year { #years }

The year view (as *Compared with* the year before) and any range longer than 12 months show spending by category for
each calendar year, with a **change** column that compares the latest year with the year before **like for like**: a
year that's still under way (say January to November) is compared with the same months of the year before, never with a
whole year. A category with nothing the year before is marked *new*.

Adding an account partway (a partner's card, say) makes later years look higher. *Compare only accounts present in every
year* leaves out accounts that don't have transactions in each of the years (and months that come from the spending
log, which has no accounts), so the comparison is fair.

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
