# Anomalies

Anomalies shows what a month's statements contain that your spending log doesn't explain. **The statements are the
truth**: once they're imported, Cash flow, Trends and Insights use their amounts, and your log's job is to add
categories, vendor names and notes to the charges it matches. So a log that's a little off isn't a problem to fix. The
one thing worth a look is **a charge you never logged**: a forgotten subscription, a double charge, a price you didn't
agree to, or fraud.

![Anomalies, October](../assets/screenshots/reconcile.png#only-light)
![Anomalies, October](../assets/screenshots/reconcile-dark.png#only-dark)

## Charges you didn't log

Each charge in the month's statements that no log entry accounts for, and that isn't a transfer between your own
accounts, gets a card:

- **Add to log** is checked on each; **Add checked to log** adds them all as Checksum entries with the statement's date
  and amount, the vendor's usual name and a guessed category (the same guess as an empty category on the
  [Spending log](spending-log.md)). Edit any of them there later.
- **Edit before adding** opens the Spending log form filled in from the charge instead.
- **Flag: I don't recognize it** moves it to *Flagged to look into*, with your note, so you can check with the bank or
  card company. **Unflag** puts it back.
- **Fine, leave it out of the log** is for a charge you don't track (a fee you don't care to log, say). It's listed
  under *Left out of the log*, with **Undo**.

The Overview's *Needs attention* shows how many charges each month still has here. Decisions are stored by a
fingerprint of the charge, so they survive re-imports and re-syncs.

## For reference

Collapsed lists with nothing to do:

Logged at a different amount
:   An entry matched to a charge whose amount differs: a tip, a bill that changed, a typo. The charge keeps your
    category and vendor name; your reports use the charged amount. The heading totals the month ("you logged $38.20
    less than was charged"), which shows how much tips and price changes add up to.

Logged, no charge in any statement
:   Cash, a purchase from an account that isn't imported, or a duplicate entry (each links to the entry, to edit or
    delete it).

Logged and charged
:   Each entry with the charge and account it matched, which also tells you which account paid (a purchase split into
    2 or 3 charges is marked).

Transfers and other transactions set aside
:   Charges not expected in the log, with the reason for each.

## Months without a spending log

Only months with a spending log are checked. Months that have statements but no log (before you started logging, or a
month you skipped) are listed as *not tracked*; they aren't errors, and they count on every other page as usual. With
no spending log at all, the page just explains what it needs.

## Months in progress { #in-progress }

A month is **in progress** while it ends after the date that statements for *all* your regularly used accounts have
reached (the earliest of their latest statements; a card you rarely use, under $50 a month on average, doesn't hold the
date back). Until then your log is the best estimate for the month, which is what Cash flow shows. In a month in
progress:

- charges already imported are checked as usual, so an unlogged one shows up as soon as its statement is in;
- entries dated after that date are listed as *Not covered by statements yet*, and aren't anything to look at.

Nothing is stored in between, so once the statements arrive the month is simply checked like any other.

![A month in progress](../assets/screenshots/reconcile-in-progress.png#only-light)
![A month in progress](../assets/screenshots/reconcile-in-progress-dark.png#only-dark)

## What gets matched, briefly

- **Exact matches** first: same sign and amount; the bank date may be up to 2 days before or 6 days after the sheet
  date (purchases post a little later). `Monthly` rows match anywhere in their month, preferring charges inside it.
  All synced months are matched together, so one charge is never used by two months, and each row gets its closest
  charge.
- **Split charges**: one sheet row can match 2 or 3 charges on the same account from the same merchant that add up to
  it exactly (card networks sometimes split a purchase).
- **At a different amount**: same vendor words, in the date window, amount within 30% and $50. Still a match: the
  charge gets your category and vendor name, and the difference is listed for reference.
- **Set aside** (not expected in the log): two opposite amounts in two of your accounts within 4 days (a card
  payment seen from both sides, a transfer to savings), or an Apple Cash transfer that arrived less its
  [instant-transfer fee](cash-flow.md#apple-cash); a charge and its refund on the same account, unless the charge
  itself is logged (then the refund should be too); and descriptions matching the
  [transfer and ignore patterns](../reference/configuration.md#reconcile). A logged transfer still matches it.

The full rules are in [How the numbers are made](../development/algorithms.md#reconciliation).
