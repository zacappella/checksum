# Trends and recurring charges

How spending is changing, and the charges that come back every month.

![Trends](../assets/screenshots/trends.png#only-light)
![Trends](../assets/screenshots/trends-dark.png#only-dark)

## Categories over time

Each category over the last six months as a sparkline (choose *6 months*, *12 months*, *24 months* or *All* at the
top), this month's amount, its **typical** month, the same month **a year ago**, and the change.
Changes above 20% are highlighted.

- **Typical** is the median of earlier months, so one unusual month (a big purchase) doesn't skew it.
- Only months where at least **70% of spending has a category** count toward typical. The pills at the top show each
  month's coverage; months below 70% are marked. Categorizing merchants on [Cash flow](cash-flow.md) or charges on [Categories](categories.md) brings older months
  in.
- A typical based on fewer than three months is marked *tentative* (†).
- When there's nothing to compare with, the change column says why:
    - **Unusual** (the row is highlighted): $50 or more this month in a category whose typical month is $0, such as
      a one-off purchase or a category you rarely use. Worth a look: it's either expected or miscategorized.
    - **New**: the same, under $50.
    - **No history**: not enough well-categorized earlier months to work out a typical month.
- Click a category to open its charges for the month on [Cash flow](cash-flow.md#charges), where you can fix any in
  the wrong category.
- A month with no statements yet is shown from your **spending log** (its pill says *from your log*). It's compared
  with typical like any month, but never counts toward typical itself, and neither do months with no spending at all.

All amounts come from your statements; the spending log only contributes categories.

## Top merchants

The biggest merchants of the last three months, with a sparkline of the last six.

## Recurring charges { #recurring }

Charges that come back at a steady amount about once a month.

![Recurring charges](../assets/screenshots/recurring.png#only-light)
![Recurring charges](../assets/screenshots/recurring-dark.png#only-dark)

Each card shows:

| Field | Meaning |
|---|---|
| Name | Yours, if you gave it one; otherwise the merchant. The bank's merchant, account and category are shown below it. |
| Amount | The usual monthly amount and the yearly total |
| In your sheet | The spending-log line it was matched to, for example *Evergreen Auto · Car · Monthly*, so you can find it on both sides. **Not logged** (in red) means it was charged in months you did log, but isn't in the log. *No spending log for those months* means its months have no spending-log tab, which is fine. Without any spending log the line isn't shown. |
| Usually | The usual day of the month |
| Last charge / Next expected | When it last posted and when it's due next |
| Badges | **price up** when the amount rose; **stopped?** when it's well overdue (a paid-off loan, a cancellation, or a move to another account) |

**Naming.** Type a name (for example *Car loan*) and click **Save name**. The name appears everywhere the charge does:
on Trends, in Insights and in the Cash flow lists. A name is tied to the merchant and its usual amount, so it survives
small price changes (within 15%), and two loans at the same servicer can have different names.

**What counts as recurring.** At least three different months; about a month apart; nearly the same amount as the month
before (within 3%, with an occasional price change allowed). A merchant's charges are split by amount first, so two
separate payments to one company are two recurring charges. A store you visit often isn't treated as a subscription,
even when some purchases happen to repeat an amount.
