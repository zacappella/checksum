# Spending log

The spending log is your own record of spending: typically a spreadsheet with one tab (or one file) per month and one
row per purchase. Checksum reads it **read-only** and checks it against your statements.

![Spending log page](../assets/screenshots/spending-log.png#only-light)
![Spending log page](../assets/screenshots/spending-log-dark.png#only-dark)

## It's optional { #optional }

Statements, cash flow, trends, recurring charges and insights all work without a spending log. With no `config.toml`
(or no `[sheet]` section in it), Checksum treats the log as not set up rather than as an error: the Overview doesn't ask
for it, and nothing warns about it. A *broken* `config.toml` is still reported.

What a log adds:

- [Reconcile](reconcile.md): what you logged checked against what the bank shows;
- categories: most transactions get theirs from the spreadsheet row they match, and other charges from the same
  merchant learn it. Without a log, categories come from the built-in description rules and from what you set on
  [Categories](categories.md). Labels typed slightly differently are counted together, and likely duplicates are
  suggested for merging there.

**Skipping months is fine too.** Months with statements but no spending-log tab (before you started logging, or a month
you didn't log) simply aren't reconciled; Reconcile lists them as *not tracked*, and they count everywhere else as usual.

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

Checksum requests **read-only** scopes only. Error messages say what to fix (an API not enabled, the folder not shared,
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
