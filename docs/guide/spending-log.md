# Spending log

The spending log is your own record of spending, one entry per purchase, checked against your statements. Keep it in
**Checksum** (the *Spending log* page), in a **spreadsheet** (CSV files or Google Drive, read-only), or both: entries
from either are counted together, so a spreadsheet can stay a backup way to log when you can't get to Checksum.

![Spending log page](../assets/screenshots/spending-log.png#only-light)
![Spending log page](../assets/screenshots/spending-log-dark.png#only-dark)

## Logging in Checksum { #checksum }

On *Spending log*, add an entry: the date (the ‹ › beside it move it a day at a time, keeping what you've typed;
or *Monthly* for a bill without an exact day), the amount, whether you spent
or received it, the vendor, a category and optional notes. After *Add*, the page stays on the form, blank and keeping the date, ready for the next entry; a
confirmation above it says what was saved. Each month's entries are listed with what checking them
against your statements found: **matched** (to which charge, and the charged amount when it differs from what you
logged), **no statement charge** (cash, or an account that isn't imported), or **waiting for statements** for a month
the statements don't reach yet. *Edit* and *Delete* are on each
row. The menu at the top jumps to any month, as on [Cash flow](cash-flow.md); the arrows beside it go one month
back or forward.

**Vendor guardrails** keep the same store from being logged under different names:

- the vendor box suggests, as you type, every vendor you've used: in Checksum, in your spreadsheet, and the merchants on
  your statements (so a store is suggested even before you first log it);
- a different spelling of a known vendor ("corner cafe ") is stored as that vendor;
- a name that's very close to a known vendor but not the same ("Corner Caffe") isn't saved until you choose: *Use
  Corner Cafe*, or *Keep* the name as typed. A genuinely new vendor is saved without a question.
- vendor names that drifted earlier (in your spreadsheet too) are suggested for merging on
  [Categories](categories.md#vendors).

**Category guardrails** keep categories from drifting:

- the category box suggests your categories, and a different spelling of one ("groceries ", "Grocery") is stored as
  that category;
- a name that isn't one of your categories isn't saved until you choose: *"Grocries" isn't one of your categories. Did
  you mean Groceries?* with a button for each close match and one to create the new category;
- left empty, the category is what you logged for that vendor before, its [merchant's category](categories.md), what
  its statement charges are, or a description rule, and the confirmation says which.

## Monthly bills { #bills }

Bills that come every month (a mortgage, loans, utilities, subscriptions) don't need retyping. Check **Repeats
monthly** when you add one, and from then on it's listed under **Bills** each month until it's logged:

- each bill is checked, with the amount to log: **the statement's charge** once that month's statement is in (with last
  month's amount beside it when they differ), otherwise the latest amount. Change any amount in its row, then **Log
  checked bills**;
- a bill without an exact day is logged as a monthly entry; one with a day, on that day;
- a bill that's already in your spreadsheet that month (same vendor and about the same amount) counts as logged, so
  it isn't logged twice;
- the latest month's entry is the bill: to change its amount, day or category for the months after, **Edit** that entry;
- **Stop** ends a bill from the month shown on (entries already logged stay); **Restart** brings it back.
- **Check all** / **Uncheck all** at the top of the list (amounts you've typed are kept);
- the list's last row is the total not logged yet;
- **Hide bills** collapses the section to one line, how many bills aren't logged and their total (remembered until
  **Show bills**).

**Monthly charges on your statements that aren't bills yet** lists steady monthly charges Checksum found, still
going, with **Add as a bill**, or **Not a bill** to stop suggesting it (a steady charge that isn't one, like a
standing transfer). Charges marked not bills are listed below it, each with **Suggest again**.

Bills aren't logged on their own: one click a month keeps you looking at the amounts, so a bill that went up, or a
subscription you meant to cancel, gets noticed.

**From statement charges:** on [Anomalies](anomalies.md), charges that were never logged can be added in one go
(**Add checked to log**), or one at a time with **Edit before adding**, which opens this form with the charge's date,
amount and vendor filled in.

Entries live in Checksum's database, which is [backed up](backups.md) automatically.

## A spreadsheet as a backup way to log { #inbox }

Once you've added your first entry in Checksum, spreadsheet rows dated from then on (for example ones you added on the
go) are listed under **From Google Sheets, not in Checksum yet**. They already count in Anomalies and Cash flow while
they wait.

- **Bring in** copies the checked rows into Checksum: each one's category goes through the same guardrails (a row whose
  category isn't one of yours needs one chosen, or confirmed as new), and from then on the spreadsheet row isn't counted
  again.
- A row that **looks like an entry you already made** (same amount, within three days) is flagged and left unchecked;
  **Same purchase: don't count it twice** links them instead.

Spreadsheet months from before you started logging in Checksum keep counting as they are; there's nothing to bring in.
The spreadsheet's own sync page is *Google Sheets* (linked from *Spending log*):

![Google Sheets page](../assets/screenshots/google-sheets.png#only-light)
![Google Sheets page](../assets/screenshots/google-sheets-dark.png#only-dark)

## Copying the log to Google Sheets { #copy }

With a Google folder of monthly Sheets, Checksum can keep a copy of what you log in it in your spreadsheets: a tab named
**Checksum** in each month's Sheet, laid out in your spreadsheet's columns (spending under *Cost*, money in under
*Payment*, *Monthly* for entries without a day) with totals. It's rewritten in the background after every change, and
the *Spending log* page says when it last copied (with **Copy now**). It's for reading your log anywhere, and a copy if
Checksum isn't available.

- **Your own tabs aren't touched.** Checksum writes only its *Checksum* tab, and never reads it back (the sync skips
  it), so its rows aren't counted twice. To log on the go, add rows to your own tab as usual: they arrive in the inbox.
- **Create each month's Sheet yourself**: a blank Google Sheet named for the month is enough. Its empty *Sheet1* is
  removed once the *Checksum* tab is added (a *Sheet1* with anything in it is kept). Google doesn't let a service account
  create files in a personal Drive, so a month without a Sheet is listed and copied once it exists. Excel files in
  Drive can't be written; *File → Save as Google Sheets* converts one.
- Turn it on with `write_log = true` under `[sheet]`, and share the folder with the service account as an **Editor**
  instead of a Viewer. This is the only thing Checksum ever writes to Google.

The rest of this page is about the spreadsheet.

## It's optional { #optional }

Statements, cash flow, trends, recurring charges and insights all work without a spending log. With no `config.toml`
(or no `[sheet]` section in it), Checksum treats the log as not set up rather than as an error: the Overview doesn't ask
for it, and nothing warns about it. A *broken* `config.toml` is still reported.

What a log adds:

- [Anomalies](anomalies.md): charges in your statements you never logged;
- categories: most transactions get theirs from the spreadsheet row they match, and other charges from the same
  merchant learn it. Without a log, categories come from the built-in description rules and from what you set on
  [Categories](categories.md). Labels typed slightly differently are counted together, and likely duplicates are
  suggested for merging there.

**Skipping months is fine too.** Months with statements but no spending-log tab (before you started logging, or a month
you didn't log) simply aren't checked; Anomalies lists them as *not tracked*, and they count everywhere else as usual.

## Layout Checksum understands

- **One month per tab or file.** The month comes from the name: `Jan 2026`, `January 2026`, `2026-01`, `01/2026`, or
  just `October` (the year then comes from a year folder, or from `default_year`). Google's download naming,
  *Spreadsheet - Tab* (for example `October - Budget`), works too.
- **A header row** within the first 15 rows, with columns for the date, amount and vendor. Common names are recognized:

    | Field | Recognized headers |
    |---|---|
    | date | Date, Day, Dt, When, Day of month |
    | amount | Amount, Amt, Cost, Price, Spent, Debit, Total spent |
    | vendor | Vendor, Merchant, Payee, Store, Description, Where, Place |
    | category (optional) | Category, Cat, Type, Categories |
    | notes (optional) | Notes, Note, Memo, Comment, Comments |
    | income (optional) | Income, Earned, Payment, Payments, Deposit, Deposits, Received, Money in |

    Other names can be mapped in [`config.toml`](../reference/configuration.md#sheetcolumns).
- **Dates** can be a day number (the tab gives the month), a full date, or **`Monthly`** for fixed bills with no
  particular day. Monthly rows are dated the 1st and marked as "day unknown"; reconciliation matches them anywhere in
  their month.
- **Amounts**: `$1,234.50`, `(12.00)`, `-12` and `12-` all work. A `-` on its own (accounting format for zero) means
  *empty*.
- **Money in**: either a separate income column (a value there is always money in), or income categories listed in
  `income_categories` when spending and income share one column. `spending_sign` says whether you type spending as
  positive or negative numbers.
- **Summary and note rows** such as `Total Spent:`, `Total Earned:`, `Delta`, `Notes` or `Comments` are skipped.

Nothing is silently dropped: a row that can't be read is kept as an **error** with its original cells.

## Sources

### CSV folder

Export each month as CSV into one folder and set `source = "csv"` and `csv_dir` in `config.toml`. Name the files by
month. Click **Sync now** after adding or changing files; unchanged tabs are skipped.

### Google Drive { #google-drive }

Checksum can read a **Drive folder** (with year sub-folders) or **one spreadsheet** with a tab per month, using a Google
Cloud *service account* that you share the folder with as a Viewer. It reads native Google Sheets **and Excel files
kept in Drive** (`.xlsx`, downloaded read-only and read locally). Cells are read the way the sheet displays them: amounts
to the cent, an accounting-format zero as `-`, dates as dates.

One-time setup:

1. In the Google Cloud Console, create a project (free).
2. Enable the **Google Sheets API** and the **Google Drive API** for it.
3. Create a **service account**, add a **JSON key**, and download it.
4. Move the key **outside any git repository** (Checksum refuses key files inside one), for example to
   `~/.config/checksum/service-account.json`, and `chmod 600` it. Delete any other copies.
5. Share the Drive folder (or spreadsheet) with the service account's email (`client_email` in the key) as **Viewer**.
   Sharing the top folder covers its sub-folders and future files.
6. Install the extras: `.venv/bin/pip install -e ".[sheets]"`.
7. In `config.toml`:

    ```toml
    [sheet]
    source = "google"
    folder = "https://drive.google.com/drive/folders/XXXXXXXX"   # or spreadsheet_id = "<URL>"
    credentials_file = "~/.config/checksum/service-account.json"
    ```

Checksum requests **read-only** scopes only, unless you turn on [copying the log to Google Sheets](#copy). Error
messages say what to fix (an API not enabled, the folder not shared,
a wrong ID); Google's own error details are never shown.

**Folders and names.** Spreadsheets are found in the folder and up to three levels of sub-folders. The year comes from
the nearest folder named like a year (`2026/October` is October 2026), so `default_year` doesn't matter there. Tabs are
named *Spreadsheet - Tab*, the same as Google's CSV downloads, so switching from CSV files to Drive keeps your data and
review decisions. If two spreadsheets in different years share a name, the later one gets the year added
(`October 2027 - Budget`); earlier names never change. Spreadsheets not named after a month (a template, say) are
listed as ignored.

**Automatic sync.** Opening the Overview syncs a Google spending log that is more than 6 hours old. See
[Overview](overview.md#automatic-spreadsheet-sync).

## Sync results

The Spending log page shows each month tab with its entries, errors and warnings, and when it was synced. A tab that
disappears from the source is reported, not deleted. Click a tab to see its rows; "Monthly" rows show as
`2026-10 (monthly)`.

## Issues { #issues }

**Spending log → Review them** (or *Needs attention* on the Overview) opens the issues queue: every row the sync couldn't
read (**errors**) or that looks suspicious (**warnings**).

![Issues queue](../assets/screenshots/issues.png#only-light)
![Issues queue](../assets/screenshots/issues-dark.png#only-dark)

Warnings include a date outside the tab's month, a zero amount, a missing vendor, and a **repeat** of an earlier row
with the same date, amount and vendor. For a repeat, both rows are shown side by side, with any bank transactions of
exactly that amount nearby: one bank charge for two rows suggests a double entry; two charges suggest two real
purchases.

Decide on each:

- **Not an issue** (with an optional note) hides it for good, even after future syncs.
- **Needs fixing** keeps it listed until you correct the sheet and sync again; it then moves to *Fixed since you
  flagged them* automatically.
- **Undo** puts it back to review.

Decisions are stored against the row's **content** (tab, kind of problem, cells), not its row number, so they survive
re-syncs and rows inserted above.
