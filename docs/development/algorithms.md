# How the numbers are made

The rules behind each figure, with the thresholds as they are in the code. If you change a rule, update this page.

## Statement validation

For a bank account, `closing = opening + Σ transactions`; for a card, `closing = opening − Σ transactions` (purchases
are negative cash flow and increase the balance owed). The difference must be exactly zero. Transactions dated more than
7 days outside the statement period, and date-led lines that couldn't be parsed, also reject the statement.

**Continuity** between an account's consecutive statements: a gap of more than 4 days suggests a missing statement,
unless the balance carries across it unchanged (no activity: banks often issue no statement then, e.g. a card with a
$0 balance); a
closing balance that differs from the next opening balance is flagged.

## Reconciliation { #reconciliation }

All synced spending-log months are matched together against the transactions around them (15 days either side).

1. **Set aside** what isn't expected in the sheet (it can still match a sheet row that records it):
    - descriptions matching `ignore_patterns` (dividends by default);
    - **transfer pairs**: a positive and a negative amount of the same size in two different accounts within 4 days
      (closest first);
    - **Apple Cash less a fee**, after every exact pair: two lines containing `Apple Cash` in different accounts within
      4 days, where the deposit is short by an instant-transfer fee (1.7%, $0.25 to $25, or the earlier 1.5%, $0.25 to
      $15; give or take a cent);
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

**Months in progress.** `covered_until` is the earliest of the latest `period_end` of each *regularly used* account:
one with on average at least $50 a month going out (the sum of its negative transactions over the days its statements
span). Rarely used accounts, which may skip statements, don't hold it back; with no regularly used account it's the
latest `period_end` of any statement. A month ending after it is
*in progress*; an unmatched sheet row dated after it (a Monthly row: in a month ending after it) goes to the month's
*waiting* list instead of becoming a finding.

Findings are identified by a fingerprint of the rows involved (sheet rows by tab and content hash, transactions by
account and row hash).

## Spending model

- Transactions set aside by the rules above (plus anything categorized *Not spending*, *Transfer*, *Savings* and
  similar) are excluded.
- An instant-transfer fee found that way is spending in the month of the deposit, under your category for *Fees*. The
  two lines stay excluded.
- Negative amounts are spending; positive amounts are income on a bank account and refunds on a card.
- **Category** priority: yours for the transaction > yours for the merchant > the matched sheet row's > learned (the
  most common category among the merchant's sheet-matched transactions with the same sign; never for Apple Cash) > description rules > Uncategorized. Positive
  amounts on a bank account take a rule's category only when it's *Not spending*; otherwise, with no category, they're
  *Income*. See [Categories](#categories) for normalization and rules. A category you set (on the transaction or
  its merchant) that isn't *Not spending* brings back a transaction set aside only by `transfer_patterns` (by
  description); transfer pairs and reversals stay set aside.
- **Other side of a transfer** (`other_sides`): for each Apple Cash line excluded by a category you set, the closest
  counted Apple Cash line without one, opposite in sign, in another account, within 4 days and 5% of the larger
  amount. Only suggested.
- **Merchant key**: one name for every charge from one store, whatever the card network prints after the name.
  Leading `ACH`/`POS`/`Debit Card Purchase` and similar words, payment-processor prefixes (`SQ *`, `TST*`, `MED*`,
  ...) and leading store codes (more digits than letters) are removed. The key is then the next word plus at most one
  more, and it ends early at the first word that is clearly not part of a name:
    - a word with a digit: store, street or phone number, date, order id (`FUELCO 147 PINEVALE` is `FUELCO`);
    - a word after a `#` or `*` (`BOOKNOOK*N12N34AB5` is `BOOKNOOK`);
    - a single letter, a US state code or `USA`, a web address (`DELIVERIT.COM`), or `INC`, `LLC`, `CORP`, `STORE(S)`,
      `WHSE`, `BY`, `OF`, `AT`;
    - the first word again (`INSURECO INSURECO PYMT` is `INSURECO`).

  A web address as the first word is the whole name (`SHOPMART.COM PINEVALE` is `SHOPMART.COM`). A word run into a
  number keeps its letters and ends the name (`ROSAS DELICATESSE1200` is `ROSAS DELICATESSE`). Apostrophes and
  trailing dashes go, so `PIE PAL'S` and `Pie Pals` are one merchant. Two different words after the brand still make
  two merchants (`BROKERCO BUY` and `BROKERCO SELL`), so a town printed right after the name (`GROCER OAKDALE #47`)
  isn't recognized; categorize those with **Merchant** once per spelling.
  Until schema v9 the key was simply the first two words; the v9 migration moved your merchant categories and
  recurring-charge names to the new keys (an old key goes to the new key its charges now have). Where merged names
  had different categories, the one covering more charges was kept and the other is listed under **Merchants
  merged** on the Categories page; two names for one recurring charge keep the later one.
- **Saved** (shown on Cash flow, month and year views) is money in minus spending (`MonthFlow.net`); negative is *overspent*.
- **Moved into savings** (`to_savings`; the rest of saved is `everyday`): per month, the sum of every transaction on
  a savings account except those set aside as interest or
  dividends (the `ignore_patterns`), plus, on other accounts, minus the amount of each transaction whose category is
  a savings label (*Savings*, *Savings transfer*, *Transfer to/from savings*, *Investment(s)*, *Saved*) and that
  isn't one leg of a transfer pair. In a provisional month: minus the amount of each sheet row with a savings label.
  A bank account is a savings account when you set it, or by default when its name matches `savings` or
  `money market`.
- **Saved vs your balances** (`balance_check`), over the months that have statements: every transaction is counted
  (income, spending, refund) or excluded, so `saved + Σ excluded = Σ all amounts = Δ bank balances + Δ card balances
  paid down`, exactly. Excluded amounts are split by reason: *ignored by rule* (interest, dividends), transfer pairs
  and reversals (whose other side falls outside the months; an instant-transfer fee is already in *saved*), and the rest (category *Not spending*/*Transfer*/savings,
  card payments by description), listed per merchant as money to or from accounts that aren't imported.
- **Partial month**: an account with statements whose periods don't cover every day of the month, counting only
  accounts that average at least $50 of spending a month.
- **Coverage**: the share of a month's spending that has a category.
- **12-month average** (Range view, by month): for each month, total spending over it and the 11 before, divided by
  12; drawn only from the 12th month of data on.
- **Year by year**: per calendar year, spending by category (statement months from their flows, months in progress
  from the spending-log rows). The change compares the latest year with the same month numbers of the year before.
  *Accounts present in every year*: only accounts with a transaction in each of the years, recomputed from their
  spending and refunds; spending-log months are then left out.
- **Typical**: the median of up to 6 earlier months that have some spending, at least 70% coverage, and aren't
  provisional.
- **Provisional (in-progress) months** (sheet categories normalized like any other): a spending-log month ending after `covered_until`. Its figures come from the
  sheet rows: positive rows are income unless the category contains "refund" (then they reduce spending), negative rows
  are spending in the row's category, and *Not spending* categories are skipped. It's never marked partial.

## Categories { #categories }

- **Label key**: lowercase, `&` becomes "and", punctuation becomes spaces, and each word loses a plural ending
  (`-ies` to `-y` for words over 4 letters; a final `-s` for words over 3 letters not ending in `ss`, `us` or `is`).
  Labels with the same key are one category, displayed with the most-used spelling. The labels counted are every
  synced spreadsheet row's, plus the categories you set on merchants and transactions.
- **Merges** are stored by label key and followed in chains (with loop protection); *keep* stops suggestions.
- **Suggestions** (never applied automatically), for each category not yet decided, not *Not spending*:
    - *contains*: its key, as whole words, contains or is contained in the key of a category used at least as often;
    - *misspelling*: a `difflib` similarity ratio of at least 0.84 with such a category;
    - otherwise *one-off*: a spreadsheet label used exactly once (categories you typed in the app are never one-offs).
- **Rules**: your `[categories] rules` first, then the built-in list in order (card payments and transfers, fees,
  insurance, groceries, dining, alcohol, gas, pets, health, utilities, subscriptions, home, transportation,
  shopping); the first match wins. Each built-in rule has a generic name and aliases ("Dining": food, restaurants,
  eating out, ...); it lands on whichever of your categories has the generic name or an alias as its key (the most
  used if several), else the generic name.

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
