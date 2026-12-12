# Configuration (`config.toml`)

Settings live in `config.toml` in your data folder (next to the database), never in the code folder. It holds
settings and **paths** to secrets, never the secrets themselves. Create a commented starter file with:

```bash
.venv/bin/python -m checksum sheet init
```

## `[sheet]`

Where the spending log comes from and how to read it. The whole section is optional: without it (or without a
`config.toml` at all) Checksum runs without a spending log.

| Setting | Values | Meaning |
|---|---|---|
| `source` | `"csv"` or `"google"` | CSV folder, or Google (Drive folder or one spreadsheet) |
| `csv_dir` | path | Folder of per-month CSV files (`source = "csv"`). Also the default statements folder for imports |
| `folder` | Drive folder URL or ID | A Drive folder of spreadsheets, with year sub-folders (`source = "google"`) |
| `spreadsheet_id` | spreadsheet URL or ID | One spreadsheet with a tab per month (`source = "google"`; use this *or* `folder`) |
| `credentials_file` | path | The service-account key (`source = "google"`). Must be outside any git repository; `chmod 600` |
| `default_year` | e.g. `2026` | Year for tabs named only by month, when no year folder says otherwise |
| `spending_sign` | `"positive"` (default) or `"negative"` | How you type spending: `12.50` or `-12.50` |
| `income_categories` | list of names | Categories that are money in, when spending and income share one amount column |
| `write_log` | `true` / `false` | Copy the log kept in Checksum into a *Checksum* tab of each month's Google Sheet ([details](../guide/spending-log.md#copy)); needs the folder shared as Editor |

### `[sheet.columns]` { #sheetcolumns }

Only needed when your headers aren't recognized automatically (see
[Spending log](../guide/spending-log.md#layout-checksum-understands)). Map a field to your header text:

```toml
[sheet.columns]
date = "Day"
amount = "Cost"
vendor = "Shop"
category = "Type"
notes = "Comment"
income = "Received"
```

## `[reconcile]` { #reconcile }

Which bank transactions aren't expected in the spending log, as case-insensitive regular expressions matched against the
description. Money moving between two **imported** accounts is recognized on its own (two opposite amounts within four
days); these patterns catch the rest, such as payments to a card you haven't imported.

| Setting | Default | Meaning |
|---|---|---|
| `transfer_patterns` | `transfer (to\|from) share`, `payment thank you`, `crd epay`, `internet transfer from account`, `autopay` | Transfers and card payments |
| `ignore_patterns` | `^dividend deposit` | Bank noise nobody logs |

```toml
[reconcile]
transfer_patterns = ["\\btransfer (?:to|from) share\\b", "\\bpayment thank you\\b", "\\bpaypal transfer\\b"]
ignore_patterns = ["^dividend deposit\\b", "^interest paid\\b"]
```

Setting a list replaces the defaults, so include the defaults you still want. An invalid pattern is reported on the
Reconcile page and the defaults are used.

## `[categories]` { #categories }

Your own description rules for categorizing statement charges that nothing else categorized (no category of yours, no
spending-log match, nothing learned). They're tried before the built-in rules, in the order written. Each is
`"Category" = "regular expression"`, case-insensitive, matched against the statement description; the category may be
one of yours (any spelling) or *Not spending*.

```toml
[categories.rules]
"Pet Care" = "kibble barn|happy paws"
"Not spending" = "brokerage deposit"
```

An invalid pattern is reported on the Reconcile page, and the analysis carries on without your config rules until
it's fixed. See [Categories](../guide/categories.md) for the built-in rules and the order categories are chosen in.

## `[statements]`

| Setting | Meaning |
|---|---|
| `folder` | Where you save statement PDFs: the default folder on the Import page. Falls back to `csv_dir` |

## `[backup]` { #backup }

| Setting | Meaning |
|---|---|
| `offsite` | A folder off this computer for encrypted backups, e.g. inside Google Drive for desktop's *My Drive*. Set it with `checksum backup --offsite FOLDER`. Without it, backups are only kept in the data folder |

See [Backups and recovery](../guide/backups.md).

## Example

```toml
[sheet]
source = "google"
folder = "https://drive.google.com/drive/folders/XXXXXXXXXXXXXXXXXXXXXXXXX"
credentials_file = "~/.config/checksum/service-account.json"
default_year = 2026
spending_sign = "positive"
income_categories = ["Salary"]

[statements]
folder = "~/Documents/Statements"
```

## Environment

| Variable | Meaning |
|---|---|
| `CHECKSUM_HOME` | Use this folder for the database, `config.toml` and the web keys instead of the default data folder |
