# Checksum

Local-first personal finance verifier. Current modules: local-only PDF statement parser, a config suggester, and a
local web workbench for checking statements. See ROADMAP.md for status.

Parses bank/card statement PDFs into signed integer-cent transactions and
**rejects any parse that doesn't tie out to the statement's printed balances**.

    python -m checksum serve                          # local web UI: upload a statement, see parse + balance check
    python -m checksum parse statement.pdf --show     # CLI parse + validate (exit 0 ok, 1 rejected, 2 no parser)
    python -m checksum parse statement.pdf --dump-text  # print extracted lines
    python -m checksum suggest statement.pdf --install  # draft + install a config for a new institution
    python -m unittest discover -s tests -t .         # run tests

## Web UI (`python -m checksum serve`)
Server-rendered Flask app with **no JavaScript and no external requests**. Upload a PDF and it shows the parse,
the balance check (opening + transactions = closing), problems/warnings, every transaction, and the extracted text
with flagged lines. For an unknown layout it shows a draft config (see below). Nothing is stored; the upload lives
in a private temp folder only while it is analyzed.
Security: binds to `127.0.0.1` only; open the URL it prints (it contains a per-run access token, then a
SameSite=Strict session cookie); Host-header allow-list, Origin check and CSRF token on POSTs; strict CSP; no-store caching.

## New institutions: `suggest`
`suggest` drafts an institution config from a statement and uses the statement's own arithmetic as an oracle: it
tries the plausible interpretations (which sections are money in / out / ignorable, which column is the amount,
bank vs card) and keeps one where the balances tie out. It reports VERIFIED or UNVERIFIED plus review notes.
Balances can prove the amounts add up, not the direction of money flow, so spot-check one deposit and one purchase.
`--install` writes `checksum/institutions/local_<name>.py` (git-ignored; every module in that package that defines
`CONFIG` is auto-registered). The draft contains labels and patterns, not transactions.

## Conventions
- `amount_cents` is signed cash flow: negative = money out / purchase, positive = money in / payment / refund.
- Bank: closing = opening + sum(amount). Card (balance owed): closing = opening - sum(amount).
- Hard failures (reject): balance mismatch, missing balances/period, date outside period,
  date-led line that couldn't be parsed. Warnings: other lines containing an amount that were skipped.

## Adding an institution by hand
1. `parse --dump-text` on a statement; redact into a synthetic fixture (never commit real statements).
2. Copy `institutions/acme_checking.py` to `institutions/local_<name>.py` and adjust regexes/sections/sign conventions.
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
