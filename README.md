# Checksum

Local-first personal finance verifier. Current modules: local-only PDF statement parser, a config suggester,
a local SQLite store (accounts, imported statements), a read-only Google Sheets / CSV spending-log reader, and a local
web workbench. See ROADMAP.md for status.

**Documentation:** Markdown in `docs/`, built with [Zensical](https://zensical.org) (`zensical.toml`). Install with
`pip install -e ".[docs]"`, then `zensical serve` (live preview) or `zensical build` (static site in `site/`).
Screenshots come only from fictional demo data: `scripts/seed_demo.py` and `scripts/docs_screenshots.py`.

Parses bank/card statement PDFs into signed integer-cent transactions and
**rejects any parse that doesn't tie out to the statement's printed balances**.

    python -m checksum serve                          # local web UI: upload a statement, see parse + balance check
    python -m checksum parse statement.pdf --show     # CLI parse + validate (exit 0 ok, 1 rejected, 2 no parser)
    python -m checksum parse statement.pdf --dump-text  # print extracted lines
    python -m checksum suggest statement.pdf --install  # draft + install a config for a new institution
    python -m checksum accounts add "Joint checking" --institution ACME --kind bank --owner joint
    python -m checksum accounts edit "Joint checking" --institution "Maple Credit Union" --last4 0001   # fix how imports find it
    python -m checksum import statement.pdf --account "Joint checking"   # stores it only if balances tie out
    python -m checksum import-folder ~/statements --dry-run   # import every PDF into its matching account
    python -m checksum reset                          # delete the local database and start fresh (asks first)
    python -m checksum sheet init | sync | tabs | problems               # read your spending log (see below)
    python -m unittest discover -s tests -t .         # run tests

## Web UI (`python -m checksum serve`)
Server-rendered Flask app with **no JavaScript**. Pages: *Check a statement* (upload a PDF: parse, balance check,
problems, transactions, extracted text with flagged lines, an **Import** button once balances tie out, and a draft
config for unknown layouts), *Review* (one month across all accounts: statement balances, every transaction, filter
by account, search), *Accounts* (owners, editing, imported statements, delete), and *Spending log* (sync status,
tabs, rows to review). Uploaded PDFs are never stored: the file lives in a private temp folder only while analyzed, and the
parsed result waits in server memory for 15 minutes so Import doesn't need a second upload.
The only outbound network traffic is the Google Sheets sync *you* trigger (read-only); everything else stays local.
Security: binds to `127.0.0.1` only; open the URL it prints (it contains an access token, then a SameSite=Strict
session cookie); Host-header allow-list, Origin check and CSRF token on POSTs; strict CSP; no-store caching.
The token and session key are kept in the private data folder, so the URL stays the same across restarts and an open
tab just needs a refresh. `serve` doesn't open a browser tab unless you pass `--open`; `--new-token` replaces the
token (signing out every open tab). While working on the code, `serve --reload` restarts the server whenever a
Python file, template or stylesheet changes; statements waiting for Import are lost on each reload.

## PDFs holding several statements
Some banks put several accounts in one PDF (a credit union's card statement followed by a share statement with
checking, savings, and so on). A config can claim only some pages (`pages`) and split them into accounts at a
header line (`segment`); a module can define `CONFIGS = [...]` for the separate documents. Each account is checked
and imported on its own: the web UI gives each its own Import button (preselecting the account whose last-4 equals
the printed sub-account id), and the CLI takes `--account KEY=ACCOUNT` per account
(`import july.pdf --account 0001=Checking`). If a page that lists transactions is read by no config, the PDF is
rejected rather than silently dropping accounts. See `tests/example_institutions/example_credit_union.py`.

## New institutions: `suggest`
`suggest` drafts an institution config from a statement and uses the statement's own arithmetic as an oracle: it
tries the plausible interpretations (which sections are money in / out / ignorable, which column is the amount,
bank vs card) and keeps one where the balances tie out. It reports VERIFIED or UNVERIFIED plus review notes.
Balances can prove the amounts add up, not the direction of money flow, so spot-check one deposit and one purchase.
`--install` writes `checksum/institutions/local_<name>.py` (git-ignored; every module in that package that defines
`CONFIG` is auto-registered). The draft contains labels and patterns, not transactions.

## Where data lives
`~/Library/Application Support/Checksum/` on macOS (override with the `CHECKSUM_HOME` environment variable), created
with 0700 permissions and outside the repo: `checksum.db` (SQLite, 0600) and `config.toml` (0600). The database holds
transactions and sheet rows in plain text: turn on FileVault (macOS full-disk encryption). Account numbers are never
stored, only an optional last four digits. Back the folder up like any financial record.
Statements enter the database only after their balances tie out (enforced in the storage layer, not just the UI);
overlapping statements never duplicate transactions; each import checks the neighbouring statements for gaps and for
opening/closing balance hand-off mismatches.

## Spending log (Google Sheets or CSV)
Expected layout: one tab per month named like `Jan 2026`, `2026-01` or `01/2026`; one row per transaction with a header
row containing Date (or Day), Amount, Vendor (or Merchant), and optionally Category and Notes. The day column may be just
a day number (the tab supplies year and month) or a full date. Other headers can be mapped in `config.toml`.
`python -m checksum sheet init` writes a commented starter `config.toml`; set `spending_sign` to match how *you* type
amounts ("positive": 12.50 means you spent $12.50) and list your income categories.

Nothing is silently dropped: rows that can't be read are recorded as errors with their original cells, and suspicious
rows (date outside the tab's month, zero amounts, a repeat of an earlier row with the same date, amount and vendor,
a missing vendor) become warnings. Those are early quality-control findings on their own.

**Without any Google access:** set `source = "csv"` and point `csv_dir` at a folder of per-month CSV exports
(File > Download > CSV for each tab). **With Google (read-only):** one-time setup (menu names may differ slightly):
1. In Google Cloud Console create a project and enable the *Google Sheets API* (free at this volume).
2. Create a *service account*, then add a JSON key to it and download the file.
3. Move the key **outside any git repo** (Checksum refuses key files inside one) and `chmod 600` it.
4. Share your spreadsheet with the service account's email address (the `client_email` in the key) as **Viewer**.
5. `pip install -e ".[sheets]"`, then set `source = "google"`, `spreadsheet_id` (the URL works) and `credentials_file`.
Workspace (company) accounts sometimes block service-account keys by policy; a personal Google account doesn't.
The key can only read what you shared with it, and Checksum requests the read-only scope.

## Conventions
- `amount_cents` is signed cash flow: negative = money out / purchase, positive = money in / payment / refund.
- Bank: closing = opening + sum(amount). Card (balance owed): closing = opening - sum(amount).
- Hard failures (reject): balance mismatch, missing balances/period, date outside period,
  date-led line that couldn't be parsed. Warnings: other lines containing an amount that were skipped.

## Adding an institution by hand
1. `parse --dump-text` on a statement; redact into a synthetic fixture (never commit real statements).
2. Copy `tests/example_institutions/acme_checking.py` to `checksum/institutions/local_<name>.py` (change its `from checksum.` imports to `from ..`) and adjust regexes/sections/sign conventions.
3. Run `parse`. Add `skip` patterns for totals/footers until warnings are clean, and let the balance check judge.

## Setup
    python3 -m venv .venv && source .venv/bin/activate
    pip install -e ".[dev]"
    python -m unittest discover -s tests -t .

## Data safety
Real statements, exports, databases, and credentials are git-ignored (see `.gitignore`).
Keep them outside the repo and never use real data in tests or fixtures.

## Applying downloaded drops (`scripts/apply_drop.py`)
Applies a tarball or git patch downloaded from a Claude session, then deletes the download.
Standard library only; file type is detected from content, not extension.

    python3 scripts/apply_drop.py                 # newest checksum* file in ~/Downloads (asks first)
    python3 scripts/apply_drop.py path/to/drop    # a specific file
    python3 scripts/apply_drop.py drop --dry-run  # report only
    # options: --dest DIR  --strip N  --force  --keep  --yes  --downloads DIR  --glob PATTERN

Safety: rejects absolute/`..` paths, links, and anything under `.git/`; stages the whole archive before
touching your tree; refuses to overwrite files with uncommitted local changes (override with `--force`);
patches are validated with `git apply --check` first. On any failure nothing changes and the download is kept.
Recommended flow: apply -> `git diff` -> run tests -> commit.

## Starting a Claude session (`scripts/prompt-prep.py`)
Claude can't see your machine, so each session starts with an uploaded snapshot of the repo.

    python3 scripts/prompt-prep.py                 # snapshot HEAD -> ~/Downloads, print a ready-to-paste prompt
    python3 scripts/prompt-prep.py --task "..."    # say what you want done (default: first unblocked ROADMAP item)
    python3 scripts/prompt-prep.py --wip           # also include uncommitted tracked changes as a diff
    python3 scripts/prompt-prep.py -n              # run all checks only
    # options: --repo DIR  --out DIR  --copy  --prune  --allow-dirty  --allow-sensitive

It uses `git archive` (tracked files only, so git-ignored data can't leak), then scans the finished archive for
sensitive file types, credential files, private keys, API tokens, and Luhn-valid card numbers, and refuses to
produce a snapshot if it finds any (findings never print the secret). Snapshots are named `snap-<repo>-<sha>.tar.gz`
so they can never match `apply_drop.py`'s `checksum*` auto-discovery. Full loop:
`prompt-prep` -> upload + paste prompt -> receive patch -> `apply_drop` -> `git diff` -> tests -> commit.

## Checking for drift (`scripts/integrity.py`)
Detects when your repo and Claude's copy have diverged (patch not applied, applied twice, local edits).
Both sides fingerprint the project with this same script; equal digests mean identical content.

    python3 scripts/integrity.py manifest             # compact manifest (paste it to Claude, or | pbcopy)
    python3 scripts/integrity.py verify 3f2a9c1b7d4e  # does this tree match a digest Claude gave you?
    python3 scripts/integrity.py compare mine.txt .   # which files differ? (dir, tarball, manifest file, or - for stdin)
    # options: --head (committed state instead of working tree)  --untracked

In a git repo it fingerprints tracked files as they are in the working tree, so uncommitted edits count as drift.
`git add -A` after applying a patch that adds files, or verification will report them missing. A pasted manifest
re-verifies its own digest, so a truncated paste is caught. This detects accidental drift, not tampering.

Typical loop: `prompt-prep` embeds the snapshot's digest in the prompt (Claude verifies the snapshot on arrival) ->
Claude returns a patch plus the expected digest -> `apply_drop` -> `git add -A` -> `integrity verify <digest>` ->
tests -> commit. If verify fails, paste `integrity manifest` into the chat to see exactly which files differ.
