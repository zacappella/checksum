# Checksum

**Checksum checks a household's spending log against what actually happened in its bank and card accounts, and turns
the result into cash flow, trends and ideas for spending less.** It runs on your own computer, shows everything in your
browser, and sends nothing anywhere.

![The Overview page with demo data](assets/screenshots/overview.png#only-light)
![The Overview page with demo data](assets/screenshots/overview-dark.png#only-dark)

!!! note "About the screenshots"
    Every screenshot in this documentation uses **fictional demo data**: a made-up household (Alex and Sam), made-up
    institutions (Maple Credit Union, Summit Bank, Orbit Financial) and made-up merchants. You can generate the same
    data yourself; see [Working on Checksum](development/contributing.md#demo-data).

## What it does

<div class="grid cards" markdown>

-   **Reads your statements**

    Statement PDFs are parsed and **only stored if their balances tie out**: opening balance plus every transaction
    must equal the closing balance printed on the statement, to the cent. One PDF can hold several accounts.
    [Importing statements](guide/importing.md)

-   **Reads your spending log**

    Your monthly budgeting spreadsheet, from a folder of CSV files or straight from Google Drive (Google Sheets and
    Excel files), synced automatically when it's stale. [Spending log](guide/spending-log.md)

-   **Spots what you didn't log**

    Each log entry is matched to its bank or card charge, which gives the charge your category and vendor name.
    A charge nothing matches is the one to look at: a forgotten subscription, a double charge, or fraud.
    [Anomalies](guide/anomalies.md)

-   **Shows where the money goes**

    Cash flow by month, spending by category compared with a typical month, recurring charges you can name, and
    rule-based ideas for spending less. Categories are cleaned up and filled in from statement descriptions, so a typo
    in the spreadsheet doesn't split a category. [Cash flow](guide/cash-flow.md) · [Trends](guide/trends.md) ·
    [Insights](guide/insights.md) · [Categories](guide/categories.md)

</div>

## Principles

The statements are the truth
:   The spreadsheet is checked against the bank, never the other way round. A statement that doesn't balance is
    rejected, not "mostly" imported.

Local only
:   The app listens on `127.0.0.1` only. Your data lives in a private folder on your computer, outside the code. The
    only network traffic is the spending-log sync you set up (read-only, unless you turn on copying your log to it).

No JavaScript, nothing external
:   Every page is plain HTML rendered by the app; charts are drawn as SVG on the server. No scripts, web fonts or
    third-party libraries are loaded, enforced by a strict Content Security Policy.
    See [Data, privacy and security](reference/privacy-security.md).

Nothing goes stale
:   Totals, trends and ideas are recomputed from the stored data every time a page loads, so importing a statement or
    syncing the spreadsheet changes every page immediately.

Decisions are remembered
:   When you mark a finding as "not an issue", name a recurring charge or categorize a merchant, that choice is kept,
    including across re-syncs and rows being inserted above it.

## Where to go next

- New here? Start with [Getting started](getting-started.md).
- Setting up the Google Drive sync? See [Spending log](guide/spending-log.md#google-drive).
- Adding a new bank? See [Institution configs](reference/institutions.md).
- Working on the code? See [Architecture](development/architecture.md) and
  [Working on Checksum](development/contributing.md).
