# Roadmap: Checksum (personal finance verifier)

_Last updated: 2026-11-22. Update this file at the end of every session._
_Claude has no memory between sessions: start a new session by uploading this file (and the project tarball) and saying "continue from ROADMAP.md"._

## Goal
Checksum is a local web app that (1) ingests financial data, (2) **verifies that the Google Sheets manual spending log matches real bank activity** (the main QC goal), and (3) analyzes spending history to find ways to save.

## Decisions (settled)
| Area | Decision |
|---|---|
| Language/stack | Python. **Flask + Jinja, server-rendered, no JavaScript, no CDN** (switched from FastAPI + HTMX on 2026-11-22: FastAPI isn't installable/testable in Claude's sandbox; business logic is framework-independent, so it's easy to revisit). SQLite. pandas/DuckDB for analytics. |
| Hosting | Local only, bound to `127.0.0.1`. Run on demand on a laptop/desktop (no daemon, no scheduler). **Implemented:** per-run access token + SameSite=Strict session, Host allow-list, Origin check, CSRF, strict CSP (no scripts), no-store caching. |
| Cost | **Entirely free.** No paid services. |
| LLMs | None for parsing: fully local. (Optional later: local model via Ollama.) |
| Region/accounts | US banks and credit cards only. Two partners; shared and separate accounts. Person attribution is inferred from **account ownership** (each account has an owner: me / partner / joint). |
| Source of truth | **Bank data is truth.** Sheet is checked against it. Sheets access is read-only; app produces a "fix list", never edits the sheet (revisit write-back later). |
| Sheet format | One tab per month; one row per transaction: day, amount, category, vendor, etc. **No account column** (so matching is pooled across all accounts). Year/month come from tab name. |
| Categories | Hybrid: app owns a canonical taxonomy + mapping table from the sheet's labels; unmapped/inconsistent labels go to a cleanup queue; sheet-vs-rule category disagreement is a QC finding. |
| History | Last few months. Design so history can be extended later (PDF backfill). |
| Analysis features wanted | Category trends over time; recurring charges / subscription detection; anomaly alerts (unusual charges, price increases); savings opportunities + what-if scenarios. (Budgets-vs-actual not selected.) |
| Secrets | OS keychain via `keyring`. Encryption at rest: OS full-disk encryption first; SQLCipher optional. Never commit real statements or secrets; real data lives outside the repo. |
| Google Sheets auth | Prefer a service account with the sheet shared as Viewer (OAuth refresh tokens in "Testing" mode reportedly expire in ~7 days: verify). |
| Aggregators | SimpleFIN rejected (~$15/yr, not free). Plaid unlikely (free tier appears sandbox-only; unverified). Teller has a free developer tier (100 live connections, needs mTLS cert/key): **optional, pending decision**. |
| Storage | stdlib `sqlite3` with a small versioned-migration runner (no Alembic). DB + config in `~/Library/Application Support/Checksum/` (override `CHECKSUM_HOME`), 0700/0600, outside the repo. Unverified statements can't enter the DB. |
| Money | Integer cents, never floats. Sign: negative = money out/purchase, positive = money in. |

## Architecture
adapters (pdf / csv-qfx / sheets / optional teller) -> raw immutable imports -> normalized tables -> reconciler -> findings -> analytics -> web UI.
Core tables: `accounts` (with owner), `imports`, `bank_txns`, `sheet_entries` (kept SEPARATE from bank_txns), `matches` (many-to-many with allocated amount, handles splits), `merchants`, `categories`, `category_map`, `rules`, `findings` (status: open/accepted/dismissed, dismissals persist).

Reconciliation notes: optimal assignment (e.g. `scipy.optimize.linear_sum_assignment`) not greedy; exclude credit-card payments and own-account transfers from the bank side; many-to-one for split purchases; cash/ATM as its own bucket; tunable amount tolerance + date window (pending vs posted, tips, refunds); infer the account from the match.

## Status
### Done
- [x] PDF statement parser (`checksum/`): config-driven line parser, integer-cent money handling, balance validation (bank and card semantics), year inference across Dec/Jan, multi-line descriptions, multi-page, ignored sections, row-hash dedupe, CLI (`python -m checksum file.pdf --show | --dump-text`). 13 unit tests passing (**synthetic fixtures only**).
- [x] Config suggester (`checksum/suggest.py`, `python -m checksum suggest`): drafts an institution config and uses the balance equation as an oracle to pick sections/signs/amount column; handles running-balance columns, Title Case headers, two-date cards, multi-page boilerplate (22 tests).
- [x] Local web workbench (`python -m checksum serve`, `checksum/web/`): upload -> parse -> balance check -> transactions + flagged extracted text; unknown layouts show a verified/unverified draft config. Token/Host/Origin/CSRF/CSP security, no JS, nothing persisted (27 tests; also run against the real server with curl). **Not yet visually checked in a browser by Claude.**
- [x] CLI restructured into `parse` / `suggest` / `serve`; institution configs auto-discovered (`local_*.py` git-ignored).
- [x] `scripts/apply_drop.py`: applies downloaded tarballs/patches safely and deletes them on success (18 tests).
- [x] `scripts/prompt-prep.py`: safe repo snapshot + secret/card scan + ready-to-paste session prompt (15 tests).
- [x] `scripts/integrity.py`: manifest/verify/compare drift checker; digest embedded in prompt-prep's prompt (22 tests).
- [x] SQLite storage (`checksum/store.py`, `paths.py`): accounts with owners, statements, bank_txns with row-hash dedupe; unverified statements refused in the storage layer; atomic imports (rollback tested); continuity checks (gaps, overlaps, opening/closing hand-off); DB/config outside the repo with 0700/0600. CLI: `accounts add|list`, `import`. 
- [x] Spending-log reader (`sheetparse.py`, `sheets.py`, `config.py`): month-tab detection, tolerant date/amount parsing, header aliases + overrides, sign convention + income categories, duplicate/zero/out-of-month/missing-vendor warnings, unreadable rows kept as errors with their original cells; CSV-folder source and read-only Google source (service account); change detection per tab; vanished tabs reported not deleted. CLI: `sheet init|sync|tabs|problems`.
- [x] Web: Import button (parsed statement held in memory 15 min), Accounts, statement view/delete, Spending-log page with Sync. Total: 214 tests. **Google source is tested against a fake HTTP session only; a live Google call has never been run (first real sync is the test).**

### Next up (suggested order)
- [ ] Onboard real institutions (blocked on user: run `serve` or `suggest --install` on one statement per institution; if a draft is UNVERIFIED, share the redacted `parse --dump-text` output)
- [ ] First live Google sync (blocked on user: service account setup per README; report any error text)
- [ ] CSV/QFX importer (the free non-PDF data path; optional if PDFs parse well)
- [ ] Category taxonomy + sheet-label mapping + cleanup queue
- [ ] Reconciler: matching, transfer/card-payment detection, findings
- [ ] Web UI: monthly reconciliation dashboard + review queue
- [ ] Analytics: category trends, recurring detection, anomalies (robust median/MAD; show confidence given short history), what-if
- [ ] Optional: Teller adapter (if approved)
- [ ] Optional: OCR (Tesseract) for scanned PDFs; local LLM fallback parsing

## Working agreement
- When the session is linked to the user's Mac (Claude desktop app, folder granted), Claude can read and write the repo directly; otherwise the patch workflow below applies. Either way, Claude cannot see git history/status unless it has a shell on the device, so verify with `integrity.py` and commit yourself.
- Without a link: Claude has no access to the local repo (and Claude Code is a paid product, which conflicts with the free-only goal). Session start: run `python3 scripts/prompt-prep.py`, upload the snapshot, paste the prompt. Session end: Claude delivers a **git patch** (or full tarball) against the snapshot's commit; Claude states the expected integrity digest of the final tree; the user runs `python3 scripts/apply_drop.py`, `git add -A`, `python3 scripts/integrity.py verify <digest>`, reviews `git diff`, runs tests, commits. On a failed verify, paste `integrity.py manifest` into the chat for a file-level diff.
- Real statements/exports never go in the repo or in chat unredacted; fixtures are synthetic.

## Open questions
1. Teller: strictly no third parties, optional later, or from the start? (asked, unanswered)
2. Which institutions/account types does each partner have? Need redacted statement layouts + a CSV/QFX sample from each.
3. **Sheet assumptions to confirm** (defaults I chose without knowing): spending is typed as *positive* numbers (`spending_sign`); income rows are in categories listed in `income_categories`; headers are Day/Date, Amount, Vendor, Category, Notes (aliases accepted); tabs are named by month. Still unknown: how splits, cash and refunds are entered, and whether layouts changed across months.
4. UI feedback: run `python -m checksum serve`, upload a synthetic or real statement, and say what's confusing, ugly, or missing (Claude has only tested behavior, not the look).
5. Privacy between partners: should separate accounts be hidden from the other partner's view, given one machine/one database?

## Session log
- 2026-11-23: Rebuilt the storage layer after the sandbox reset; added the spending-log reader (CSV + Google), CLI commands and web pages. Python 3.11+ now required (tomllib). Fixed fd leak on corrupt PDFs and a connection leak on failed Store init. 214 tests.
- 2026-11-22 (newest): PDF parsing + UI: config suggester with balance-equation oracle, Flask web workbench, CLI subcommands, auto-discovered configs; switched web stack to Flask (see Decisions).
- 2026-11-22 (latest): Added `scripts/integrity.py` (drift checker) and wired its digest into prompt-prep.
- 2026-11-22 (later still): Added `scripts/prompt-prep.py` + tests (snapshot, secret/card scan, prompt generation).
- 2026-11-22 (later): Added `scripts/apply_drop.py` + tests for the download->apply->delete workflow; moved to patch-based delivery.
- 2026-11-22: Name chosen: **Checksum** (package renamed from `finparse`; added pyproject.toml and .gitignore for the initial commit). Requirements discovery; architecture agreed; built and tested PDF parser with balance validation; documented free-only constraint; created this roadmap.
