# Legacy: sandbox sync tools

!!! info "Retired"
    These scripts date from when Checksum was developed with Claude on the free plan, where Claude worked in its own
    sandbox and couldn't see this repository. Every session started from an uploaded snapshot and ended with a patch
    to apply locally, and these tools kept the two copies in sync safely.

    With Claude Code working directly in the repository, none of this is needed: changes are made, tested and
    committed in place. The scripts (and their tests) are kept in `scripts/` in case that workflow is ever needed
    again, but they're no longer part of day-to-day work.

The old loop was: `prompt-prep` → upload the snapshot and paste the prompt → receive a patch → `apply_drop` →
`git add -A` → `integrity verify <digest>` → review `git diff` → run the tests → commit.

## Applying downloaded drops (`scripts/apply_drop.py`)

Applies a tarball or git patch downloaded from a Claude session, then deletes the download. Standard library only; the
file type is detected from content, not extension.

```bash
python3 scripts/apply_drop.py                 # newest checksum* file in ~/Downloads (asks first)
python3 scripts/apply_drop.py path/to/drop    # a specific file
python3 scripts/apply_drop.py drop --dry-run  # report only
# options: --dest DIR  --strip N  --force  --keep  --yes  --downloads DIR  --glob PATTERN
```

Safety: rejects absolute and `..` paths, links, and anything under `.git/`; stages the whole archive before touching
your tree; refuses to overwrite files with uncommitted local changes (override with `--force`); patches are validated
with `git apply --check` first. On any failure nothing changes and the download is kept. Recommended flow: apply →
`git diff` → run tests → commit.

## Starting a session (`scripts/prompt-prep.py`)

When Claude couldn't see your machine, each session started with an uploaded snapshot of the repository.

```bash
python3 scripts/prompt-prep.py                 # snapshot HEAD -> ~/Downloads, print a ready-to-paste prompt
python3 scripts/prompt-prep.py --task "..."    # say what you want done (default: first unblocked ROADMAP item)
python3 scripts/prompt-prep.py --wip           # also include uncommitted tracked changes as a diff
python3 scripts/prompt-prep.py -n              # run all checks only
# options: --repo DIR  --out DIR  --copy  --prune  --allow-dirty  --allow-sensitive
```

It uses `git archive` (tracked files only, so git-ignored data can't leak), then scans the finished archive for
sensitive file types, credential files, private keys, API tokens and Luhn-valid card numbers, and refuses to produce a
snapshot if it finds any (findings never print the secret). Snapshots are named `snap-<repo>-<sha>.tar.gz` so they can
never match `apply_drop.py`'s `checksum*` auto-discovery.

## Checking for drift (`scripts/integrity.py`)

Detects when your repository and Claude's copy have diverged (a patch not applied, applied twice, local edits). Both
sides fingerprint the project with this same script; equal digests mean identical content.

```bash
python3 scripts/integrity.py manifest             # compact manifest (paste it to Claude, or | pbcopy)
python3 scripts/integrity.py verify 3f2a9c1b7d4e  # does this tree match a digest Claude gave you?
python3 scripts/integrity.py compare mine.txt .   # which files differ? (dir, tarball, manifest file, or - for stdin)
# options: --head (committed state instead of working tree)  --untracked
```

In a git repository it fingerprints tracked files as they are in the working tree, so uncommitted edits count as drift.
Run `git add -A` after applying a patch that adds files, or verification will report them missing. A pasted manifest
re-verifies its own digest, so a truncated paste is caught. This detects accidental drift, not tampering.

`prompt-prep` embedded the snapshot's digest in the prompt (Claude verified the snapshot on arrival); Claude returned a
patch plus the expected digest of the result. If `verify` failed, pasting `integrity manifest` into the chat showed
exactly which files differed.
