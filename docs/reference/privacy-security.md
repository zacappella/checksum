# Data, privacy and security

Checksum handles bank data, so it's built to keep it on your computer and to make mistakes visible rather than silent.

## Where data lives

| What | Where |
|---|---|
| Database (accounts, statements, transactions, spreadsheet rows, your decisions) | `checksum.db` in the data folder |
| Settings | `config.toml` in the data folder |
| Web access token and session key | `web-keys.json` in the data folder |
| Google service-account key | Wherever `credentials_file` points; refused inside a git repository |
| Your bank configs | `checksum/institutions/local_*.py` (git-ignored) |
| Backups on this computer | `backups/` in the data folder (private), with `status.json` and, after a failure, `backup.log` (errors and file paths, no transactions) |
| Backups off this computer | The folder set as `[backup] offsite`, encrypted with your passphrase (kept in the OS keychain) |

The data folder is created with permissions `0700` and its files `0600`. Uploaded PDFs are written to a private
temporary folder only while analyzed, then deleted; statement PDFs are never copied into the database. Turn on full-disk
encryption (FileVault on macOS; on Ubuntu and most Linux systems, the disk-encryption option offered when installing):
the database holds transactions in plain text, and so do the backups kept on this computer. Backups written off
this computer are encrypted (AES-256-GCM, scrypt-derived key) before they leave it; see
[Backups and recovery](../guide/backups.md).

## Network

- The web app listens on **127.0.0.1** only.
- The only outbound traffic is the spending-log sync from Google, which you set up, using **read-only** scopes
  (`spreadsheets.readonly`, `drive.readonly`) and only reaching files shared with the service account. If you turn on
  [copying the log to Google Sheets](../guide/spending-log.md#copy) (`write_log`), Checksum also uses the `spreadsheets`
  scope to write one tab, named *Checksum*, in your month Sheets; nothing else is written.
- No analytics, telemetry, fonts, scripts or libraries are fetched from anywhere.

## The web app

| Protection | Detail |
|---|---|
| Access token | Required once per browser, then a `SameSite=Strict`, `HttpOnly` session cookie. Kept with the session key in the data folder so restarts keep the same URL; `serve --new-token` replaces both |
| Host allow-list | Only `localhost`, `127.0.0.1` and `::1` are accepted, which blocks DNS-rebinding attacks |
| Origin check | Unsafe requests from another origin are refused |
| CSRF token | Required on every form submission |
| Content Security Policy | `default-src 'none'`; styles and images only from the app itself; **no scripts at all**; no framing |
| Other headers | `no-store` caching, `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: same-origin` |
| Redirects | Only to paths on the app itself (never another site) |

### Why no JavaScript

Much of what the app shows comes from text you don't fully control: merchant names in PDFs, cells in a spreadsheet
others can edit, uploaded files. Templates escape it all; the no-scripts policy is a second line of defense, so even if
something slipped through, nothing could run on pages showing your finances. It also keeps every page testable without a
browser. The trade-off is that charts are drawn on the server and interactions are forms. This is a recorded decision
that can be revisited (allowing scripts served by the app itself, never third-party ones).

## Correctness safeguards

- A statement that doesn't balance can't be stored (enforced in the storage layer).
- A PDF with a transactions page no config reads is rejected, so accounts can't be silently dropped.
- Spreadsheet rows that can't be read are kept as errors with their original cells.
- Imports are atomic: a statement is stored completely or not at all.
- Only the last four digits of an account number are ever stored.
