# Roadmap: Checksum (personal finance verifier)

_Last updated: 2026-11-24. Update this file at the end of every session._
_Claude Code works directly in this repository; start a session by asking it to continue from ROADMAP.md._

## Goal
Checksum is a local web app that (1) ingests financial data, (2) **verifies that the Google Sheets manual spending log matches real bank activity** (the main QC goal), and (3) analyzes spending history to find ways to save.

## Decisions (settled)
| Area | Decision |
|---|---|
| Language/stack | Python. **Flask + Jinja, server-rendered, no JavaScript, no CDN** (switched from FastAPI + HTMX on 2026-11-22: FastAPI isn't installable/testable in Claude's sandbox; business logic is framework-independent, so it's easy to revisit). SQLite. pandas/DuckDB for analytics. |
| Client-side code | **Reaffirmed 2026-11-23: no JavaScript, no outside libraries/CDNs/web fonts.** Enforced by the CSP (`default-src 'none'`, no `script-src`). Why: (1) defense in depth on pages showing financial data built from untrusted text (PDF merchant names, editable sheet cells, uploads): even if escaping failed, nothing could run; (2) nothing third-party: no page views reported to another server, no supply-chain code on financial pages, works offline; (3) every page is testable with plain HTTP. Consequences: charts are server-drawn SVG (CSS-variable colors, SVG `<title>` tooltips, data table fallback); interactions are forms. **Revisit trigger:** see Decision point D1 under Open questions. |
| Hosting | Local only, bound to `127.0.0.1`. Run on demand on a laptop/desktop (no daemon, no scheduler). **Implemented:** access token + SameSite=Strict session (token and session key kept 0600 in the data folder so restarts keep the URL; `serve --new-token` rotates), Host allow-list, Origin check, CSRF, strict CSP (no scripts), no-store caching. `serve` opens no browser tab unless `--open`. |
| Cost | **Entirely free.** No paid services. |
| LLMs | None for parsing: fully local. (Optional later: local model via Ollama.) |
| Region/accounts | US banks and credit cards only. Two partners; shared and separate accounts. Person attribution is inferred from **account ownership** (each account has an owner: me / partner / joint). |
| Source of truth | **Bank data is truth.** Sheet is checked against it. Sheets access is read-only; app produces a "fix list", never edits the sheet (revisit write-back later). |
| Sheet format | One tab per month; one row per transaction: day, amount, category, vendor, etc. **No account column** (so matching is pooled across all accounts). Year/month come from tab name. **Confirmed on the real sheet:** CSV downloads named `<Month> - Budget`; `Cost` column for spending (positive) and `Payment` column for money in; fixed bills dated `Monthly` (no day); `Total Spent:` / `Total Earned:` / `Delta` summary rows. |
| Categories | **Built 2026-11-23/24:** the sheet's own labels are the categories (no fixed taxonomy). Spelling variants merge automatically; duplicates and one-offs are suggested for the user to Merge / Keep; built-in description rules land on the user's names; per-merchant and per-charge overrides. Category order: this charge > its merchant > matched sheet row > learned (same merchant, same direction) > rule > Uncategorized. (Not built: flagging sheet-vs-rule category disagreements as findings.) |
| History | Last few months. Design so history can be extended later (PDF backfill). |
| Analysis features wanted | Category trends over time; recurring charges / subscription detection; anomaly alerts (unusual charges, price increases); savings opportunities + what-if scenarios. (Budgets-vs-actual not selected.) |
| Secrets | OS keychain via `keyring`. Encryption at rest: OS full-disk encryption first; SQLCipher optional. Never commit real statements or secrets; real data lives outside the repo. |
| Google Sheets auth | Prefer a service account with the sheet shared as Viewer (OAuth refresh tokens in "Testing" mode reportedly expire in ~7 days: verify). |
| Aggregators | **No third-party bank connections (decided 2026-11-24).** Statements stay manual PDF downloads, imported by content (file names don't matter). SimpleFIN, Plaid and Teller are all out. |
| Other importers | **CSV only if ever needed** (a bank whose PDFs can't be read); QFX/OFX and OCR not planned unless a statement requires them (decided 2026-11-24). |
| Storage | stdlib `sqlite3` with a small versioned-migration runner (no Alembic). DB + config in `~/Library/Application Support/Checksum/` (override `CHECKSUM_HOME`), 0700/0600, outside the repo. Unverified statements can't enter the DB. |
| Money | Integer cents, never floats. Sign: negative = money out/purchase, positive = money in. |
| Institution configs | Real ones are `checksum/institutions/local_*.py` (git-ignored: back them up). Synthetic examples live in `tests/example_institutions/` so the app only knows real institutions. A module may define `CONFIGS` (several documents in one PDF); `pages` claims pages, `segment` splits sub-accounts, `undated` handles undated amount lines. A page that lists transactions but no config reads fails the whole PDF. |
| Review decisions | Decisions on findings are stored against a content fingerprint (not row numbers), so they survive re-syncs and inserted rows. "Needs fixing" items close themselves when the underlying problem disappears. |

## Architecture
adapters (pdf / sheets; csv only if ever needed) -> raw immutable imports -> normalized tables -> reconciler -> findings -> analytics -> web UI.
Core tables: `accounts` (with owner), `imports`, `bank_txns`, `sheet_entries` (kept SEPARATE from bank_txns), `matches` (many-to-many with allocated amount, handles splits), `merchants`, `categories`, `category_map`, `rules`, `findings` (status: open/accepted/dismissed, dismissals persist).

Reconciliation notes: optimal assignment (e.g. `scipy.optimize.linear_sum_assignment`) not greedy; exclude credit-card payments and own-account transfers from the bank side; many-to-one for split purchases; cash/ATM as its own bucket; tunable amount tolerance + date window (pending vs posted, tips, refunds); infer the account from the match.

## Status
### Done
- [x] PDF statement parser: config-driven line parser, integer-cent money, balance validation (bank and card semantics), year inference across Dec/Jan, multi-line descriptions, multi-page, ignored sections, row-hash dedupe.
- [x] **Multi-statement PDFs**: one PDF -> one statement per account (`pages`, `segment`, `CONFIGS`); period from closing date + cycle length; year-less period starts; undated transaction lines; fail-closed when a transactions page is read by no config.
- [x] **Real institutions onboarded** (local configs): a credit union (card + a statement covering several share accounts), a store card (Daily Cash Adjustment lines; interest dated at period end; Monthly Installments purchases counted in their own month), an airline card, and the partner's bank and card. 11 accounts; all statements Dec 2025 / Jan 2026 to Oct/Nov 2026 tie out to the cent and chain month to month (one card skips statements in months with a $0 balance and no activity).
- [x] Config suggester (`suggest`), with the balance equation as oracle.
- [x] SQLite storage: accounts (owner, institution, last4; editable), statements, bank_txns; unverified statements refused in the storage layer; atomic imports; continuity checks; migrations v1-v10 (v7 category merges + per-charge categories, v8 savings accounts, v9 merchant keys, v10 buckets); `reset` command (asks first; keeps config).
- [x] Imports: single statement (web, CLI `import --account KEY=ACCOUNT`), whole folder (web Import page with preview, CLI `import-folder [--create-accounts --owner] [--dry-run]`); statements matched to accounts by institution + last-4; re-runs only add what's new.
- [x] Spending-log reader: CSV folder + read-only Google source; Google-style CSV names (`Spreadsheet - Tab`); separate income column (`Payment`); `-` amounts; `Monthly` rows (dated the 1st, `day_known` = false); summary rows skipped. Real Sep/Oct tabs: 0 errors, totals match the sheet's own summary rows.
- [x] Spending-log **Issues** queue: errors and warnings with context (duplicate pairs side by side, bank transactions of the same amount nearby); decisions Not an issue / Needs fixing / undo, persisted across syncs; fixed items detected.
- [x] Web UI: **Overview** home (needs attention: open issues, missing statements, balance hand-off mismatches, accounts without statements, stale/failed sync; balances; getting-started checklist), **Review** (one month across accounts, filter, search), Spending log, Accounts (edit), Import (folder + single statement). `serve --reload` for development.
- [x] ~~Helper scripts: `apply_drop.py`, `prompt-prep.py`, `integrity.py`~~ (retired 2026-11-23 with direct repo access; documented in docs/development/sandbox-sync-tools.md).
- Tests: synthetic fixtures only.

- [x] **Reconciler + Reconcile page** (`checksum/reconcile.py`, `/reconcile`; design below): exact, split-charge and amount-differs matching across all synced months; transfers, card payments, reversals and dividends set aside; findings reviewable (Not an issue / Other account / Needs fixing, fixed detection); open findings on the Overview. On real data (Oct 2026): 54 matched, 2 amount differs, 7 only in statements, 50 only in the sheet (mostly the partner's accounts, not imported), 21 set aside. Configurable via `[reconcile]` in config.toml.
- [x] **Analytics** (`checksum/analytics.py`, `web/charts.py`; pages Cash flow, Trends, Insights), recomputed from stored data on every request (no cached totals, so imports/syncs/resets show immediately):
  - spending model: transfers/card payments/reversals left out via the reconciler's rules (a card purchase counts once); positive = income on bank accounts, refund on cards; categories = yours (per merchant) > matched spending-log row > learned from the same merchant; "Not spending" category for money moved to savings/other accounts; partial months flagged (accounts under $50/month of spending ignored);
  - Cash flow: money in vs spending chart with net line, savings rate, category shares vs typical, largest transactions, assign categories to uncategorized merchants, balances over time (cash, card debt, net);
  - Trends: per-category sparklines vs typical (median of months at least 70% categorized; tentative under 3 months), top merchants, recurring charges with price-rise flags;
  - Insights: fees (annual fee vs card usage, wire/late/interest), price rises (+1% to +50%), category spikes (informational), frequent small purchases, smaller recurring charges, uncategorized spending; Doesn't apply / Not now (30 days); what-if calculator; count on the Overview;
  - charts are server-drawn SVG (no JS: see D1), themed via CSS variables, with SVG tooltips.
- [x] **Recurring charges you can name** (Trends > Recurring charges): streams split by amount (a servicer with two loans = two streams), steady month to month (within 3%, an occasional price change allowed), linked to the spending-log row they match ("Lender · Loan · Monthly"), usual day, last/next charge, "stopped?" flag. Names (`recurring_names`: merchant + usual amount, survives changes within 15%) show everywhere the charge appears.
- [x] **Live Google sync from a Drive folder** (`folder = ...` in config.toml): year sub-folders, native Google Sheets *and* Excel files kept in Drive (downloaded read-only, read with openpyxl; cells rendered as displayed, accounting zero = "-"); year from the folder name; tab names stay "<spreadsheet> - <tab>" so data and decisions carry over from CSV; read-only scopes (drive.readonly, spreadsheets.readonly). Needs the Sheets **and** Drive APIs enabled and the folder shared with the service account. First real sync 2026-11-23: June-November, 636 entries, 0 errors; Sep/Oct identical to the CSVs.
- [x] **Auto-sync**: opening the Overview re-syncs a Google spending log older than 6 hours (failures recorded and shown, not retried every load).
- [x] **Documentation site** (`docs/`, `zensical.toml`, Zensical 0.1.3): getting started, a page per screen, configuration/CLI/institution-config references, privacy and security, architecture, algorithms and thresholds, contributing. Screenshots from a fictional demo household (`scripts/seed_demo.py`) taken with headless Chrome (`scripts/docs_screenshots.py`). Fixed along the way: price rises stayed visible only in the month they happened; the header's theme switch wrapped at 1280 px.
- Tests: 390.

### Built 2026-11-23/24 (after the reconciler and analytics)
- [x] **Months in progress**: Reconcile lists their rows as *waiting for statements* instead of findings; Cash flow and Trends use the spending log for them, labelled "(log)". The cut-off is the earliest of the latest statement ends of regularly used accounts ($50+/month going out), so one account's later statement (e.g. a partner's mid-month close) doesn't turn other accounts' rows into findings, and a rarely used card doesn't hold it back.
- [x] **Spending log optional**: everything except Reconcile works from statements alone.
- [x] **Categories** (see Decisions): Categories page with labels to review, uncategorized charges, merged spellings and rule-filled charges. Real data: uncategorized spending dropped to one large one-off plus a few small charges before the user's own fixes.
- [x] **Merchant grouping by store**: keys stop at the store number, town, street or order id (383 merchants became 311 on real data); a v9 migration moved merchant categories and recurring names, with conflicts listed under "Merchants merged" on Categories.
- [x] **Parser engine**: `Section(in_period_only=True)`, `dated_at_end`, `description_after_amount`, `trim`, amounts without a leading zero (".32"). Continuity no longer flags a gap the balance carries across unchanged.
- [x] **Saved**: money in minus spending (or *overspent*), with the part moved into savings accounts (accounts flagged as savings, default by name) and the change in everyday accounts.
- [x] **Cash flow, one page for a month or a year**: Month | Year switch, previous/next arrows, month picker; tiles, chart (the chosen month highlighted), spending and money-in categories that open to their charges with *This one* / *Merchant (n)* fixes (each charge shows its merchant, transaction count and category split). Month view adds typical amounts, largest transactions, uncategorized merchants and balances; year view the month table with totals. `/year` redirects.
- [x] **Learned categories per direction**: deposits learn only from deposits, charges from charges.
- [x] **Trends**: *Unusual* (highlighted; $50+ in a category that's usually $0), *New* (under $50) and *No history*; category names link to their charges.
- [x] **Buckets** (2026-11-24, schema v10): categories grouped into buckets (Essential and Non-essential to start; add, rename, recolor or delete more), a category in one bucket at most. Set on Categories per category or with each bucket's grouped checklist (in this bucket / without a bucket, with Select all / in other buckets). Nothing assigned automatically (bucket suggestions were tried and removed at the user's request). Cash flow shows a spending-by-bucket bar and marks categories, their charges and the largest transactions with their bucket's color; the money in and spending tiles link to their tables.
- [x] **Saved vs your balances** (2026-11-24): a box on Cash flow (month and year) showing how Saved becomes the change in bank balances minus card debt: interest, money to or from accounts not imported (listed per merchant), transfers crossing the period's edge. It always adds up exactly. Prompted by a year's Saved being far above the real change: part went to paying off the previous year's card balances, and a loan payoff marked Not spending plus payment-app transfers to people marked Transfer were really spending (for the user to recategorize).
- [x] **Docs**: kept current with every change, screenshots from the fictional demo household; `scripts/docs_check.py` builds the docs without touching the live `zensical serve` preview.

### Next up
Nothing scheduled: the app does what it set out to do. Possible later work, only when there's a reason:
- [ ] CSV importer, if a bank's PDFs ever can't be read.
- [ ] Flag spending-log rows whose category disagrees with what the description rules say (a gas station logged as Food).

For the user (in the app, not code):
- [ ] Categories page: review the suggested label merges and one-offs.
- [ ] Cash flow (Year, Money in → Refund): give large one-off deposits their real category, or *Not spending* if it was a transfer.

### Reconciler design (agreed and built 2026-11-23)
- Per spending-log month: match each sheet row to one bank/card transaction across all imported accounts (pooled: the sheet has no account column). Same sign, exact amount; date window: bank date from 2 days before to 6 days after the sheet date; `Monthly` rows match anywhere in the month (+/- 5 days). Optimal, not first-come: within an amount, assign in date order.
- Second pass for near misses: same vendor words, close date, amount differs (tips, pending vs posted) -> "amount differs" finding.
- Bank side excludes money moving between your own accounts: pairs of opposite amounts in two imported accounts within 4 days, plus configurable description patterns (card payments, share transfers). Excluded rows are listed, not hidden; a sheet row that records a transfer still matches.
- Findings: in the sheet but not in any statement; in a statement but not in the sheet; amount differs. Reviewable like Issues (Not an issue / Needs fixing, with notes; persisted by fingerprint). Expect sheet rows paid from accounts that aren't imported (the partner's bank and card) to show as sheet-only until those accounts are imported.
- Nav: Overview, Reconcile, Transactions (the former Review page), Spending log, Accounts, Import.
- Known gaps: money in/out of Apple Cash (not an imported account) shows as "only in statements" unless `apple cash` is added to `transfer_patterns`; a refund is set aside with its charge only when neither is in the sheet.

## Working agreement
- **Documentation is part of every change** (decided 2026-11-23): `docs/` (Markdown, built with Zensical) must describe what the app does. A change to pages, fields, rules/thresholds, commands, settings or the schema updates the matching docs page (see docs/development/contributing.md "Keep it current"); visible UI changes retake screenshots from demo data (`scripts/seed_demo.py`, `scripts/docs_screenshots.py`). Docs never contain real names, institutions, amounts or account numbers.
- Claude Code (Pro plan, desktop app) works directly in the repository: it edits, runs the tests and the real app, and commits and pushes to `main` when asked. The free-plan snapshot/patch workflow (`prompt-prep.py`, `apply_drop.py`, `integrity.py`) is retired (2026-11-23); the scripts stay in `scripts/` and are documented in docs/development/sandbox-sync-tools.md.
- Real statements/exports never go in the repo or in chat unredacted; fixtures are synthetic.

## Open questions
1. ~~Teller~~ Answered 2026-11-24: no third-party bank connections, ever (see Decisions).
2. ~~Which institutions?~~ Answered: a credit union and two cards. Partner: a bank and a card, imported 2026-11-24. credit union line-of-credit layout and Visa transaction lines not yet seen (no activity).
3. ~~Sheet assumptions~~ Mostly answered (see Sheet format). Still unknown: how splits, cash and refunds are entered.
   _Original note:_ **Sheet assumptions to confirm** (defaults I chose without knowing): spending is typed as *positive* numbers (`spending_sign`); income rows are in categories listed in `income_categories`; headers are Day/Date, Amount, Vendor, Category, Notes (aliases accepted); tabs are named by month. Still unknown: how splits, cash and refunds are entered, and whether layouts changed across months.
4. ~~UI feedback~~ Ongoing: the user drives the real UI; Claude checks pages in the browser pane.
5. ~~Privacy between partners~~ Answered 2026-11-23: no hiding; both partners see all accounts (one shared view).

### Decision points (settled for now; revisit when the trigger applies)
- **D1. Allow local JavaScript?** Current: no (see Decisions: Client-side code). Middle ground if revisited: keep the ban on outside libraries/CDNs, but allow JS files served by the app itself (`script-src 'self'`, libraries vendored at pinned versions, no inline scripts), as progressive enhancement: every page must still work without JS. Would buy: interactive charts (zoom, series toggles), instant what-if sliders, filtering and review decisions without page reloads. Costs: more code and dependency updates to track, some tests need a real browser, slightly larger attack surface. Trigger: server-drawn charts or form-based what-if feel too limited in practice.

## Session log
- 2026-11-24: Category normalization and rules; the partner's parsers and the store-card interest/installment fix (all 50 new statements imported); saved and the savings-account setting; a Year page, then merged into Cash flow with a Month | Year switch; expandable categories with per-charge and per-merchant fixes (money in too); merchant grouping by store (v9); learned categories per direction; Trends unusual-spending flags; Reconcile in-progress cut-off based on every regular account. Decisions: no third-party bank connections; CSV only if needed. Later: category buckets with colors on Cash flow; Saved vs your balances. 390 tests. Nothing scheduled next.
- 2026-11-23 (later): Real data end to end. Multi-statement PDFs (credit union), configs for the real institutions, folder import (CLI + web), reset, account editing, Review/Overview/Issues pages, stable serve URL, spending-log layout support (Payment column, Monthly rows, Google CSV names). Fixed: same-origin form posts refused (`Origin: null`), suggest crash on masked account numbers, cards matched to the wrong account in bulk import, preview not seeing already-imported statements. Then the reconciler + Reconcile page (Review renamed Transactions). 284 tests. Then UI refresh (theme switch, new logo) and analytics: Cash flow, Trends, Insights. 304 tests.
- 2026-11-23: Rebuilt the storage layer after the sandbox reset; added the spending-log reader (CSV + Google), CLI commands and web pages. Python 3.11+ now required (tomllib). Fixed fd leak on corrupt PDFs and a connection leak on failed Store init. 214 tests.
- 2026-11-22 (newest): PDF parsing + UI: config suggester with balance-equation oracle, Flask web workbench, CLI subcommands, auto-discovered configs; switched web stack to Flask (see Decisions).
- 2026-11-22 (latest): Added `scripts/integrity.py` (drift checker) and wired its digest into prompt-prep.
- 2026-11-22 (later still): Added `scripts/prompt-prep.py` + tests (snapshot, secret/card scan, prompt generation).
- 2026-11-22 (later): Added `scripts/apply_drop.py` + tests for the download->apply->delete workflow; moved to patch-based delivery.
- 2026-11-22: Name chosen: **Checksum** (package renamed from `finparse`; added pyproject.toml and .gitignore for the initial commit). Requirements discovery; architecture agreed; built and tested PDF parser with balance validation; documented free-only constraint; created this roadmap.
