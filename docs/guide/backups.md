# Backups and recovery

Statements can always be imported again from their PDFs, but what you type into Checksum (merchant and charge
categories, label merges, buckets, decisions on findings and spreadsheet rows, recurring-charge names, account settings)
exists only in its database. Checksum backs that database up for you.

## What happens automatically

While the app is open, Checksum makes a backup **at most once a day**, in the background (the first page you open after
a day has passed starts it):

- a **copy on this computer**, in `backups/` inside the [data folder](../getting-started.md#start-the-app), private like
  the rest of it;
- if you set one up, an **encrypted copy off this computer** (below).

Each copy is made with SQLite's own backup feature (a plain file copy of a database in use can catch it half-written)
and checked before it counts. Kept: the 5 newest (however close together), one a day for a week, one a week for a month and one a month for a
year; older ones are deleted.

The [Overview](overview.md) has a **Backups** section with when each copy was last made, and *Needs attention* warns
when there's none yet, the last one failed or is more than two days old, the off-computer copy failed, or it isn't set
up.

### When a backup fails { #failures }

The Overview shows the reason until a backup works again. Checksum tries again an hour later, or as soon as you restart
it; `checksum backup` tries right away. If only the off-computer copy failed, the copy on this computer still counts,
and the next try is the next daily backup.

Every failure is also added to `backup.log` in the `backups/` folder, with the time, the Python version and the full
error, so it can be looked into later. The log stays on this computer and is kept after backups work again; once it
passes 256 KB, its oldest half is dropped.

If the reason says **Python was updated or removed while Checksum was running**, restart Checksum. This happens when,
for example, Homebrew upgrades Python while the app is open.

## A copy off this computer (Google Drive)

A lost, stolen or broken laptop takes the local copies with it, so keep one more somewhere else. Checksum writes it to a
folder that something else syncs, such as the *My Drive* folder that **Google Drive for desktop** keeps on your
computer (Dropbox, iCloud Drive or an external drive work the same way). It never signs in to Google itself.

1. Install [Google Drive for desktop](https://www.google.com/drive/download/) and sign in. Your Drive appears as a folder
   (on a Mac, under `~/Library/CloudStorage/GoogleDrive-<your account>/My Drive`).
2. Create a folder in it for the backups, for example *Checksum backups*.
3. Tell Checksum about it, and set the passphrase that encrypts the copies:

    ```bash
    .venv/bin/python -m checksum backup --offsite "$HOME/Library/CloudStorage/GoogleDrive-<your account>/My Drive/Checksum backups"
    .venv/bin/python -m checksum backup --set-passphrase
    .venv/bin/python -m checksum backup
    ```

The last command makes a backup straight away and reports where the encrypted copy went.

!!! warning "Keep the passphrase in your password manager"
    The off-computer copies are encrypted (AES-256-GCM, with a key derived from your passphrase by scrypt), so Google
    only ever sees unreadable files. Without the passphrase they can't be opened by anyone, including you. Checksum
    keeps it in this computer's keychain (the macOS Keychain; the system keyring on Linux) so automatic backups don't
    need you, but a new computer will ask for it.

Every encrypted copy is decrypted again right after it's written and compared with the original, so a copy that
couldn't be restored is reported as a failure instead of being trusted.

Backups need the `backup` extra: `.venv/bin/pip install -e ".[backup]"`.

## Commands

| Command | What it does |
|---|---|
| `checksum backup` | Back up now (local copy, plus the off-computer copy if set up) |
| `checksum backup --status` | When each kind of copy was last made, how many are kept, whether a passphrase is set, and the failure log if there is one |
| `checksum backup --offsite FOLDER` | Use this folder for off-computer copies (saved in `config.toml`) |
| `checksum backup --set-passphrase` | Set the passphrase for off-computer copies (asked twice; at least 12 characters) |
| `checksum restore FILE` | Replace the database with a backup (see below) |

## Restoring

Stop `checksum serve`, then:

```bash
.venv/bin/python -m checksum restore "path/to/checksum-20261128-194630.ckb"
```

`.db` files are the copies on this computer; `.ckb` files are the encrypted ones (it uses the passphrase in the
keychain, or asks for it). Checksum first opens and checks the backup and shows what's in it (when it was made, and how
many accounts, statements, transactions and spreadsheet entries), then asks you to type `restore`. The database it
replaces is kept next to it as `checksum.db.before-restore-<time>`, so a restore can itself be undone.

## Starting over on a new computer

1. Install Checksum ([Getting started](../getting-started.md)), with the `backup` extra.
2. Install Google Drive for desktop and sign in, so the backups folder appears.
3. Restore the newest `.ckb` from it (you'll be asked for the passphrase).
4. Copy your bank configs (`checksum/institutions/local_*.py`) and, if you use one, your Google service-account key;
   neither is in the backup.
5. Set up off-computer backups again (`--offsite` and `--set-passphrase`).

Keep your statement PDFs somewhere backed up too (Time Machine, or your Drive): with them and a backup, everything can
be rebuilt.
