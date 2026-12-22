# Categories

Every chart, typical month and spending idea is grouped by category, so two problems would quietly skew them:
statement charges that never got a category, and spreadsheet labels typed slightly differently from month to month.
The **Categories** page deals with both.

![Categories](../assets/screenshots/categories.png#only-light)
![Categories](../assets/screenshots/categories-dark.png#only-dark)

## Buckets { #buckets }

Buckets group categories: **Essential** and **Non-essential** to start, and any you add (*New bucket*: a name and a
color). Each bucket shows what its categories added up to over the last 12 months; *Edit* renames it, changes its
color or deletes it (its categories are left without a bucket).

Each bucket card lists its categories. To fill a bucket, click **Choose categories** on its card. The checklist is
grouped: the categories already in the bucket (checked), those **without a bucket**, and those in each other bucket
(under its name and color). Check every category that belongs and save. A category is in one bucket at most, so
checking one from another bucket moves it, and unchecking one leaves it without a bucket. **Select all** in the
*Without a bucket* group checks all of those at once (highlighted, and not saved until you save; *Undo* clears them). You can also set categories one at a
time in the **Your categories** table and click **Save buckets**. Nothing is put in a bucket for you. A bucket follows
the category through spelling variants and merges.

On [Cash flow](cash-flow.md), a bar shows how each month's (or year's) spending splits between your buckets, and every
category and charge is marked with its bucket's color.

## Where a charge's category comes from

In order of priority:

1. **This charge**: a category you set on one transaction (a one-off like a house deposit or a check).
2. **Its merchant**: a category you set for every charge from the merchant.
3. **The spending log**: the category of the log entry it was matched to (see [Anomalies](anomalies.md#what-gets-matched-briefly)).
4. **Learned**: the category most often used for the same merchant's matched transactions in the same direction:
   a deposit only learns from deposits, a charge only from charges (so money you receive through a payment app
   doesn't take the category of what you paid through it). Apple Cash is never learned from: each payment can be for
   something different, so one you haven't labelled or logged stays uncategorized.
5. **Rules**: words in the statement description that identify common kinds of merchant (see below).
6. Otherwise **Uncategorized**.

Money coming into a bank account is *Income* unless one of the first four says otherwise; the rules only take it out of
income when they recognize money moving between accounts (a card payment, a transfer).

## Spelling is handled for you

Labels that differ only in capitals, spacing, punctuation, `&` versus "and", or a plural are one category, shown with
the spelling you use most. "Groceries", "groceries " and "Grocery" count together; the *Also* column of **Your
categories** lists the other spellings found under each.

## Labels to review

Anything beyond spelling is your call, so nothing is merged on its own. The page suggests:

- **likely duplicates**: a label that contains another one ("Dining out" and "Dining") or looks like a misspelling of
  one ("Gass" and "Gas"), suggested into the more-used category;
- **one-offs**: a spreadsheet label used only once ("Farm stand"), which usually belongs in a broader category.

For each, **Merge** counts it (every spelling of it) under the category in the box, which you can change; **Keep**
leaves it its own category and stops suggesting it. Your spreadsheet isn't changed. Decisions are listed under **Your
decisions**, each with **Undo**. Labels that mean *Not spending* (Savings, Transfer and similar) aren't suggested,
since merging them changes nothing.

The Overview's *Needs attention* list shows how many labels are waiting.

## Other side of a transfer? { #other-side }

Shown when you labelled an Apple Cash line as a transfer and a line going the other way in another account, for about
the same amount, still counts. **Label it Transfer** leaves it out too; if it was something else, give it its own
category and it isn't suggested again. See [Apple Cash](cash-flow.md#apple-cash).

## Vendors to review { #vendors }

Vendor names drift the same way ("Corner Caffe", "Pet Haven" and "PetHaven"), which splits a place's history and makes
the vendor box suggest several spellings. Below the labels, **Vendors to review** lists vendor names in your spending
log that look like the same place: the same apart from punctuation or spaces, one starting the other ("Marla's" and
"Marla's Deli"), or a likely misspelling. Each is suggested into the more-used name.

**Merge** renames your Checksum entries and bills to the name in the box (which you can change), and reads spreadsheet
rows under it (your spreadsheet isn't changed), so its history counts together and the vendor box suggests one name;
typing the old name later stores the merged one. **Keep** leaves them apart and stops suggesting it. Decisions are
listed under **Your vendor decisions** with **Undo**, which stops reading spreadsheet rows under the other name;
Checksum entries already renamed keep the new name.

## Filling in the blanks

Charges in months without a spending log, and charges the log missed, have no sheet row to take a category from. Built-in
rules recognize common kinds of merchant from the description: restaurants and delivery apps, grocery stores, gas
stations, pharmacies and clinics, insurers, utilities and phone companies, streaming services, home-improvement and
moving companies, pet stores, liquor stores, card payments and bank fees.

A rule's category lands on **one of yours** when you have a matching one: restaurants go to your *Food* if that's what
you call it, pet stores to your *Pet Care*. Only when you have no matching category does a rule use its own name
(*Dining*, *Pets*, ...). **Filled in by rules** lists every charge a rule categorized, so you can check them.

To add rules of your own (tried before the built-in ones), see
[`[categories]` in config.toml](../reference/configuration.md#categories).

## Uncategorized spending

The largest charges nothing could categorize, each with a category box (suggesting your existing categories) and two
buttons:

- **This one** sets the category for that charge only. Use it for one-offs: a large wire, a check, a single purchase
  at a shop you'll never visit again. They're listed under **Categories you set on single charges**, with **Remove**.
- **Merchant** sets it for every charge from the merchant, past and future (the same as on
  [Cash flow](cash-flow.md)). The button shows how many uncategorized charges it would cover.

Type **Not spending** to leave a charge out altogether (money moved to savings or to an account you own).

A merchant is the name at the start of the description, without the store number, town, street or order id card
networks add after it, so every charge from one store (or one chain) is one merchant: `FUELCO 147 PINEVALE MD` and
`FUELCO 821 1200 MAPLE ROAD` are both **Fuelco**. See [the merchant key](../development/algorithms.md#spending-model)
for the exact rule.

A category set on a charge is stored by the transaction's account and content, so it survives re-importing the
statement.

## Merchants merged

This version groups charges into merchants more broadly than before. If two of the old merchant names that are now
one merchant had different categories, the one covering more charges was kept, and both are listed here with the
names they came from and how many charges each covered. **OK** keeps the category shown; **Use ...** switches the
merchant to the other one. The same list shows recurring charges that had two names (the later one was kept; rename
it on [Trends](trends.md)). The section only appears while there's something to review.
