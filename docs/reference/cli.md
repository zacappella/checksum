# Command line

Everything the web app does can also be done from the command line:

```bash
.venv/bin/python -m checksum <command> [options]
```

Commands use the data folder (or `CHECKSUM_HOME`).

## `serve`

Run the web app on `127.0.0.1`.

| Option | Meaning |
|---|---|
| `--port PORT` | Port (default 8765) |
| `--open` | Also open the URL in your browser (off by default; an open tab keeps working after a restart) |
| `--new-token` | Replace the access token, signing out every open tab |
| `--reload` | Restart when code, templates or styles change (development) |

## Statements

### `parse PDF`

Parse and validate a statement without storing it. Exit code 0 if it balances, 1 if rejected, 2 if no config knows the
layout. A PDF holding several accounts prints each one.

| Option | Meaning |
|---|---|
| `--show` | Print the parsed transactions |
| `--dump-text` | Print the extracted text lines (what the parser sees) |

### `import PDF`

Store a statement (only if it balances).

| Option | Meaning |
|---|---|
| `--account ACCOUNT` | Account name or ID. For a PDF holding several accounts, `KEY=ACCOUNT` per account (KEY is the printed account ID or name, e.g. `0001=Joint checking`); repeatable. Sub-accounts not named are matched to an account whose last 4 digits are their ID, or skipped |
| `--replace` | Re-import a period that's already stored |

### `import-folder FOLDER`

Import every statement PDF in a folder into the matching accounts.

| Option | Meaning |
|---|---|
| `--create-accounts` | Create an account for each balanced statement that has none (needs `--owner`) |
| `--owner me\|partner\|joint` | Owner for created accounts |
| `--dry-run` | Show what would happen; write nothing |
| `--replace` | Re-import periods already stored |

Exit code 1 if anything was rejected, unreadable or had no account.

### `suggest PDF`

Draft an institution config from a statement of an unknown bank; prints it with review notes and says whether its
balances tie out (VERIFIED) or not.

| Option | Meaning |
|---|---|
| `--name NAME` | Institution name (default: guessed) |
| `--install` | Save it as `checksum/institutions/local_<name>.py` |
| `--force` | Overwrite an existing local config |

## Accounts

```bash
.venv/bin/python -m checksum accounts list
.venv/bin/python -m checksum accounts add "Joint checking" --institution "Maple Credit Union" --kind bank --owner joint --last4 0001
.venv/bin/python -m checksum accounts edit "Joint checking" --owner joint --last4 0001
```

`edit` takes `--name`, `--institution`, `--kind`, `--owner` and `--last4` (`--last4 ""` clears it). The type can't change
once statements are imported.

## Spending log

| Command | Meaning |
|---|---|
| `sheet init` | Create a commented starter `config.toml` in the data folder |
| `sheet sync [--force]` | Read the month tabs and store their entries (`--force` re-parses unchanged tabs) |
| `sheet tabs` | Show synced tabs and the last sync |
| `sheet problems [TAB] [--errors-only] [--limit N]` | Show rows that couldn't be read or look suspicious |

## Backups

| Command | Meaning |
|---|---|
| `backup` | Back up now: a checked copy in the data folder, plus an encrypted copy off this computer if set up |
| `backup --status` | When backups last ran, where they are, whether a passphrase is set |
| `backup --offsite FOLDER` | Use this folder (e.g. in Google Drive) for encrypted off-computer copies |
| `backup --set-passphrase` | Set the passphrase for encrypted copies (kept in the OS keychain) |
| `restore FILE [--yes]` | Replace the database with a backup (`.db` or encrypted `.ckb`); the current one is kept aside |

See [Backups and recovery](../guide/backups.md).

## `reset`

Delete the database (accounts, statements, synced spreadsheet rows and review decisions) and start fresh. Asks you to
type `reset`; `--yes` skips the question (required when not run from a terminal). `config.toml` is kept.
