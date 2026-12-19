# Architecture

Checksum is a small Python package: a statement parser, a SQLite store, a spending-log reader, a reconciler, an
analytics layer, and a server-rendered Flask web app on top. Business logic doesn't depend on the web framework, and
nothing derived (totals, matches, trends) is stored: it's recomputed from the canonical tables on each request.

```mermaid
flowchart TB
    PDF[Statement PDFs] --> X[extract.py<br/>text lines]
    X --> R[registry.py<br/>detect configs]
    R --> G[generic.py<br/>parse per account]
    G --> V[validate.py<br/>balance tie-out]
    V -->|only if balanced| DB[(store.py<br/>SQLite)]
    SH[Spending log<br/>CSV / Google Drive] --> S[sheets.py + sheetparse.py]
    S --> DB
    DB --> REC[reconcile.py]
    DB --> AN[analytics.py]
    REC --> AN
    REC --> WEB[web/<br/>Flask + Jinja + SVG charts]
    AN --> WEB
    DB --> WEB
```

## Modules

| Module | Responsibility |
|---|---|
| `extract.py` | PDF to text lines (`pdfplumber`), page and line numbers kept; file hashing |
| `institutions/` | Bank layout configs (`CONFIG` / `CONFIGS`), auto-discovered; real ones are `local_*.py` |
| `registry.py` | Which configs apply to a PDF (by `detect`), which pages each claims; rejects unclaimed transaction pages |
| `generic.py` | The config-driven line parser: periods, sections, segments (sub-accounts), dates, amounts |
| `money.py` | Money tokens to integer cents (never floats) |
| `validate.py` | The balance equation and other self-consistency checks |
| `suggest.py` | Drafts a config for an unknown layout, using the balance equation as an oracle |
| `store.py` | SQLite schema and migrations, imports (atomic, balance-checked), queries, review decisions |
| `bulk.py` | Folder import: parse, match each statement to an account, import or preview |
| `sheetparse.py` | Spending-log tab names, headers, dates, amounts, problems (errors and warnings) |
| `sheets.py` | Spending-log sources (CSV folder, Google spreadsheet, Google Drive folder incl. Excel) and sync |
| `config.py` | `config.toml` parsing and validation |
| `reconcile.py` | Matching sheet rows to transactions; transfers and set-aside rules; findings with fingerprints |
| `analytics.py` | Spending model, categories, monthly flows, recurring charges, insights |
| `vendors.py` | Vendor-name merge suggestions (likely duplicates in the spending log), like category label review |
| `log_export.py` | Copies the spending log kept in Checksum into a *Checksum* tab of each month's Google Sheet (the only Google write) |
| `backup.py` | Consistent database copies, encryption (AES-256-GCM, scrypt), retention, restore, backup health, failure log |
| `categories.py` | Category label normalization, merge suggestions, built-in description rules |
| `web/__init__.py` | The Flask app: security guard, routes, theme, auto-sync, `serve` |
| `web/charts.py` | Server-drawn SVG charts (bars, lines, sparklines, meters) |
| `web/analysis.py` | Single-PDF analysis for the upload page |
| `cli.py` | The command line |
| `paths.py` | The private data folder |

## Database

SQLite with a small migration runner (`PRAGMA user_version`); each migration is a SQL string appended to `MIGRATIONS`
in `store.py`, or, for a data migration, a function that gets the connection (v9 moves merchant decisions to the new
[merchant key](algorithms.md#spending-model)); each runs in one transaction with its version bump. Current schema
version: **9**.

| Table | Holds |
|---|---|
| `accounts` | Name, institution, kind (bank/card), owner (me/partner/joint), last 4 digits, savings (1/0, or empty: by name) |
| `statements` | One per account and period: opening/closing balance, source hash; unique per account and period |
| `bank_txns` | Statement transactions in signed cents (negative = money out); de-duplicated per account by a row hash |
| `sheet_tabs`, `sheet_entries`, `sheet_problems` | The synced spending log: tabs, rows (with `day_known` for Monthly rows), problems (with a content fingerprint) |
| `sheet_syncs` | Sync history (source, time, success, summary) |
| `sheet_reviews` | Decisions on spending-log problems |
| `recon_reviews` | Decisions on charges you didn't log (flagged, left out), shown on Anomalies |
| `merchant_categories` | Categories you assigned to merchants |
| `txn_categories` | Categories you assigned to single transactions (account + row hash) |
| `category_merges` | Your label decisions: merged into another category, or kept separate (keyed by normalized label) |
| `buckets`, `category_buckets` | Buckets of categories (name, color, order; Essential and Non-essential to start) and which bucket each category is in (by normalized label) |
| `recurring_names` | Names you gave recurring charges (merchant + usual amount) |
| `merchant_merges` | Conflicts left when merchant keys were merged (v9): the category or name kept and the one dropped |
| `insight_reviews` | Dismissed or snoozed insights |

Conventions: money is integer cents; sign is negative for money out; dates are ISO strings; decisions are keyed by
**fingerprints** of content (never row IDs), so they survive re-syncs and re-imports.

## Web app

- Flask + Jinja, server-rendered, **no JavaScript**; every interaction is a link or a form with a CSRF token.
- Each request opens its own SQLite connection (so `reset` takes effect on the next page load).
- Uploaded statements wait in memory (15 minutes, at most 10 uploads) until imported.
- Theme (system/light/dark) is a cookie rendered as `data-theme` on `<html>`; CSS variables do the rest.
- Charts are SVG strings built in Python, colored by CSS classes, with `<title>` tooltips; sizes use SVG attributes
  because the CSP forbids inline styles.

## Decisions

Settled decisions and open questions are tracked in `ROADMAP.md` in the repository, including why the app has no
JavaScript (decision point D1) and why bank APIs aren't used for these accounts.
