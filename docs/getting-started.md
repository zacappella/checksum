# Getting started

## Requirements

- macOS or Linux (for example Ubuntu) with **Python 3.11 or newer**. Check with `python3 --version`: the one that
  comes with macOS is older, so install a newer one there (`brew install python`).
- Statement PDFs downloaded from your bank's website (text PDFs; scanned images aren't supported).
- Optionally, a monthly spending spreadsheet (CSV files, or a Google Drive folder).

## Install

On Ubuntu (and Debian), Python's virtual-environment module and git are separate packages; install them first:

```bash
sudo apt install python3-venv git
```

Then, on any system:

```bash
git clone https://github.com/zacappella/checksum.git
cd checksum
python3 -m venv .venv
.venv/bin/pip install -e .
```

Optional extras:

| Extra | Install | What it adds |
|---|---|---|
| `sheets` | `.venv/bin/pip install -e ".[sheets]"` | Reading the spending log from Google Drive (Google Sheets and Excel files) |
| `backup` | `.venv/bin/pip install -e ".[backup]"` | Encrypted backups off this computer ([Backups and recovery](guide/backups.md)) |
| `dev` | `.venv/bin/pip install -e ".[dev]"` | Generating synthetic statement PDFs for the tests |
| `docs` | `.venv/bin/pip install -e ".[docs]"` | Building this documentation |

## Start the app

```bash
.venv/bin/python -m checksum serve
```

It prints a URL containing an access token, for example `http://127.0.0.1:8765/?token=...`. Open it once; after that
the tab stays signed in, and the URL stays the same across restarts (a refresh is enough). Pass `--open` to have it open
the browser for you.

Your data is kept in a private folder (permissions `0700`):

- macOS: `~/Library/Application Support/Checksum/`
- Linux: `$XDG_DATA_HOME/checksum/` (usually `~/.local/share/checksum/`)

Set `CHECKSUM_HOME` to use a different folder, for example to try the demo data.

!!! tip "Try it with demo data first"
    ```bash
    .venv/bin/python scripts/seed_demo.py --home /tmp/checksum-demo --years 5
    CHECKSUM_HOME=/tmp/checksum-demo .venv/bin/python -m checksum serve
    ```
    This gives you the same fictional household as the screenshots, without touching your own data.

## First steps

1. **Import your statements.** On the **Import** page, point it at the folder where you save statement PDFs, click
   **Preview**, then **Import**. Accounts are created for you (choose the owner), or matched to accounts you created.
   File names don't matter: the bank and account are recognized from the PDF's contents.
   [More](guide/importing.md)
2. **Log your spending** (optional): add entries on the **Spending log** page, and/or keep a spreadsheet. For a
   spreadsheet, run `.venv/bin/python -m checksum sheet init` to create a commented `config.toml`, point it at a CSV
   folder or a Google Drive folder, and sync it from *Spending log* → *Google Sheets* (a Google source also syncs on its
   own when you open the Overview). Without any log, everything except Anomalies still works.
   [More](guide/spending-log.md)
3. **Set up backups off this computer** ([Backups and recovery](guide/backups.md)): what you type into Checksum exists
   only in its database.
4. **Work through the Overview.** Its *Needs attention* list links to everything waiting on you: reconciliation
   differences, spreadsheet rows to review, missing statements and ideas for spending less.

## Every month

1. Download the new statements into your statements folder and run the folder import (only new ones are imported).
2. Open the Overview: a Google spending log syncs automatically; a CSV one needs a fresh export and **Sync now**.
3. Look at what's new on **Anomalies** and **Insights**.

## Starting over

`.venv/bin/python -m checksum reset` deletes the database (accounts, statements, synced spreadsheet rows and your
review decisions) after asking you to type `reset`. Your `config.toml`, statement PDFs and spreadsheet are untouched,
so everything can be rebuilt with an import and a sync.
