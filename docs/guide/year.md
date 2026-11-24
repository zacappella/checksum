# Year

The year so far, added up: money in, spending, saved and moved into savings for every month and in total, spending per category,
and money in per category. Choose another year at the top when your data spans more than one.

![Year](../assets/screenshots/year.png#only-light)
![Year](../assets/screenshots/year-dark.png#only-dark)

## What you see

- **Tiles**: total money in, spending (with the monthly average), saved (money in minus spending, with its share of
  money in) and how much of it moved into savings, with the rest left in everyday accounts.
- **Month by month**: the same figures for each month as a chart and a table with a total row. Each month links to
  its [Cash flow](cash-flow.md) page.
- **Spending by category**: each category's total for the year, the total divided by the number of months shown,
  how many months it appears in, and its share of the year's spending. Refunds reduce their category, so a category
  can be slightly negative. **Click a category** to open the charges behind it (see below).
- **Money in by category**: salary, refunds to a bank account, reimbursements and so on. These open to their
  deposits too, with the same fixes; a deposit that's really money moving between your accounts can be changed to
  *Not spending*.

## Checking a category's charges

An open category lists every charge in it for the year: date, description (with the name you gave a recurring
charge, and the spreadsheet vendor it was matched to), account, amount, and where its category came from (*spending
log*, *learned*, *rule*, *set for the merchant*, *set on this charge*). The entries add up to the category's total.

Under each description is the **merchant** the charge is grouped under (the description without card-network
prefixes and store numbers, e.g. *Corner Cafe*), how many charges that merchant has in all your data, and, when
they're not all in one category, how they're split ("12 charges in 2 categories: Dining 10, Groceries 2"). That tells
you whether fixing the whole merchant is right.

If a charge is in the wrong category, type the right one (your categories are suggested) and choose:

- **This one** to change just that charge;
- **Merchant (n)** to change all *n* transactions from that merchant, and future ones. A merchant's category
  applies to money in and money out alike (a payment app you both pay and receive from), and the count includes both.

The page reloads with the same category open. A month in progress lists its spreadsheet rows instead (marked
*Spending log*); change those in the spreadsheet, since there's no statement transaction yet.

## Rules

The figures follow the same rules as Cash flow: money moving between your own accounts isn't spending, a card
purchase counts once, when it's made, and **saved** is money in minus spending, wherever it ended up (see
[Saved](cash-flow.md#saved)).

A month the statements don't reach yet (normally the current one) uses your spending log, and the page says so. A
partial month (an account's statements don't cover all of it) is flagged, since its totals may be low. Uncategorized
spending is its own row, with a link to [Categories](categories.md).
