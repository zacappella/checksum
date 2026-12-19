# Importing statements

Statements come from PDFs you download from your bank's website. Checksum recognizes the bank and accounts from the
**contents** of each PDF, so the file name doesn't matter (`Statement (3).pdf` is fine).

!!! important "Only balanced statements are stored"
    A statement is stored only if its opening balance plus every parsed transaction equals the closing balance printed
    on it, exactly. This is enforced in the storage layer, not just the UI, so an incomplete or misread statement can
    never become data.

## Import a folder

**Import** → *Import a folder*. The folder defaults to your statements folder from `config.toml`.

![Import page](../assets/screenshots/import.png#only-light)
![Import page](../assets/screenshots/import-dark.png#only-dark)

1. Choose whether to **create an account** for statements that have none yet, and the **owner** for new accounts
   (me, partner, joint). You can rename them and change the owner later.
2. Click **Preview**. Nothing is written. Each statement is listed with what would happen:

    | Result | Meaning |
    |---|---|
    | would import | Balanced, and goes to the account shown (existing or new) |
    | already imported | That account already has this statement period |
    | rejected | Doesn't balance (the difference is shown); not stored |
    | no account | Balanced, but no account matches and you didn't ask to create one |
    | unreadable | Not a known bank layout, damaged, or not really a PDF |

3. Click **Import N statement(s)**.

Running it again later only adds what's new, so the routine is: save new PDFs into the folder, import the folder.

### macOS isn't letting Checksum read the folder { #macos-access }

macOS protects *Documents*, *Desktop*, *Downloads* and cloud drives, and asks before an app may read them. Checksum has
the access of the app you started it from (Terminal, iTerm, ...). If that was refused, or was reset, the import says so:

1. Open **System Settings > Privacy & Security > Files & Folders**, find that app, and turn on the folder.
2. Quit the app completely and reopen it, then start Checksum again.

Or keep the statements in a folder macOS doesn't protect, such as one directly in your home folder.

### How statements find their account

A statement goes to the account with the **same institution** (the name the statement is read as, for example
*Maple Credit Union*) and, for banks that print a sub-account number, the **same last 4 digits**. It never falls back to
"any card account" when importing a folder, so a card statement can't land on another bank's card. Fix a mismatch by
editing the account's institution or last 4 digits on its page ([Accounts](transactions-accounts.md#accounts)); the
institution field suggests the exact names.

### One PDF, several accounts

Some banks put several accounts in one PDF, for example a credit card statement followed by a share statement with
checking, savings and other sub-accounts. Each account becomes its own statement, is checked on its own, and is
imported into its own account. A page that lists transactions but that no config reads makes the whole PDF fail, so an
account can never be silently dropped.

## Check a single statement

**Import** → *Check a single statement*: upload one PDF to see how it parses before (or instead of) importing:

- the balance check (tie-out), with the opening, printed and computed closing balances;
- every parsed transaction, money in and out;
- the extracted text with each line marked: parsed as a transaction, looked like one but wasn't parsed, or contains an
  amount but was skipped;
- an **Import** button per account once it balances. The parsed result is kept in memory for 15 minutes so you don't
  need to upload again; the PDF itself is never stored.

## A bank Checksum doesn't know yet

Uploading a statement from an unknown bank shows a **draft config**: Checksum tries the plausible interpretations
(which sections are money in or out, which column is the amount, bank or card) and keeps the one whose balances tie out.
It says whether the draft is *verified* or not. Save it with:

```bash
.venv/bin/python -m checksum suggest statement.pdf --install
```

See [Institution configs](../reference/institutions.md) for writing or adjusting one by hand.

## Limits

- Scanned (image-only) PDFs have no text and are rejected.
- Bank CSV/OFX exports aren't read; use the PDF statement.
