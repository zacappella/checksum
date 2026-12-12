"""python -m checksum {parse,suggest,serve,accounts,import,sheet} ..."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import ConfigError, load_sheet_config, write_template
from .extract import extract_lines
from .models import NoParserError, ParseError
from .money import fmt_cents
from .paths import config_path, db_path
from .registry import parse_pdf_all
from .store import AlreadyImported, ImportRejected, Store, StoreError, suggest_account
from .validate import validate


def cmd_parse(a) -> int:
    if a.dump_text:
        for p, n, t in extract_lines(a.pdf):
            print(f"p{p}:{n:03d}  {t}")
        return 0
    try:
        stmts = parse_pdf_all(a.pdf)
    except NoParserError as e:
        print(f"ERROR: {e}\nTry: python -m checksum suggest {a.pdf}", file=sys.stderr)
        return 2
    except ParseError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    all_ok = True
    for stmt in stmts:
        rep = validate(stmt)
        all_ok &= rep.ok
        if len(stmts) > 1:
            print(f"\n== {_part_name(stmt)}")
        print(f"{stmt.institution}: {stmt.period_start} .. {stmt.period_end}")
        print(f"opening {fmt_cents(stmt.opening_cents)}  closing {fmt_cents(stmt.closing_cents)}  "
              f"computed {fmt_cents(rep.computed_closing_cents)}  txns {len(stmt.transactions)}")
        if a.show:
            for t in stmt.transactions:
                print(f"  {t.posted}  {fmt_cents(t.amount_cents):>12}  {t.description}")
        for w in rep.warnings:
            print(f"WARN: {w}")
        for p in rep.problems:
            print(f"FAIL: {p}")
        print("OK: balances tie out" if rep.ok else "REJECTED: do not import this statement")
    if len(stmts) > 1:
        print(f"\n{sum(validate(s).ok for s in stmts)} of {len(stmts)} account statements tie out.")
    return 0 if all_ok else 1


def _part_name(stmt) -> str:
    label = f"{stmt.account_label} (ID {stmt.account_key})" if stmt.account_key else stmt.account_label
    return f"{stmt.institution}: {label}" if label else stmt.institution


def cmd_suggest(a) -> int:
    from .institutions import __path__ as inst_path
    from .suggest import suggest_config

    s = suggest_config(extract_lines(a.pdf), a.name)
    status = "VERIFIED: the draft parses this statement and its balances tie out" if s.verified else \
        "UNVERIFIED: the draft does not tie out; treat it as a starting point"
    print(f"# {status} ({len(s.statement.transactions)} transactions)", file=sys.stderr)
    for n in s.notes:
        print(f"# note: {n}", file=sys.stderr)
    if a.install:
        dest = Path(inst_path[0]) / f"local_{s.slug}.py"
        if dest.exists() and not a.force:
            print(f"ERROR: {dest} exists (use --force to overwrite)", file=sys.stderr)
            return 1
        dest.write_text(s.module_text)
        print(f"Installed {dest} (git-ignored; picked up automatically). Re-run `parse` on the PDF to confirm.",
              file=sys.stderr)
    else:
        print(s.module_text, end="")
    return 0 if s.verified else 1


def cmd_serve(a) -> int:
    from .web import run_server

    return run_server(port=a.port, open_browser=a.open, reload=a.reload, new_token=a.new_token)


def _store() -> Store:
    return Store(db_path())


def cmd_accounts_add(a) -> int:
    with _store() as st:
        try:
            acct = st.create_account(a.name, a.institution, a.kind, a.owner, a.last4)
        except StoreError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1
    print(f"Created account {acct.id}: {acct.name} ({acct.institution}, {acct.kind}, owner: {acct.owner})")
    return 0


def cmd_accounts_edit(a) -> int:
    changes = {k: getattr(a, k) for k in ("name", "institution", "kind", "owner", "last4") if getattr(a, k) is not None}
    if not changes:
        print("Nothing to change: pass --name, --institution, --kind, --owner and/or --last4.", file=sys.stderr)
        return 2
    with _store() as st:
        acct = st.find_account(a.account)
        if acct is None:
            print(f"ERROR: no account {a.account!r}. See: python -m checksum accounts list", file=sys.stderr)
            return 2
        try:
            acct = st.update_account(acct.id, **changes)
        except StoreError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1
    last4 = f", last4 {acct.last4}" if acct.last4 else ""
    print(f"Updated account {acct.id}: {acct.name} ({acct.institution}, {acct.kind}, owner: {acct.owner}{last4})")
    return 0


def cmd_accounts_list(a) -> int:
    with _store() as st:
        accts, stats = st.accounts(), st.account_stats()
    if not accts:
        print("No accounts yet. Add one: python -m checksum accounts add NAME --institution X --kind bank --owner me")
    for x in accts:
        s = stats[x.id]
        span = f"{s['first']} to {s['last']}" if s["first"] else "nothing imported"
        print(f"{x.id:>3}  {x.name:<28} {x.kind:<5} {x.owner:<8} {s['statements']} statement(s), {s['txns']} txns, {span}")
    return 0


def _resolve_targets(st: Store, stmts, specs: list[str]) -> tuple[dict[int, object], list[str]]:
    """--account values -> {statement index: Account}. A PDF with one statement takes a bare account name/id;
    with several, each value is KEY=ACCOUNT (KEY: the printed account id or name). Statements not named are matched
    to an account whose last4 is their printed id, or skipped."""
    targets, errors = {}, []
    for spec in specs:
        key, sep, name = spec.rpartition("=")
        if not sep and len(stmts) == 1:
            idx = [0]
        else:
            idx = [i for i, s in enumerate(stmts) if sep and key.strip().lower() in
                   {s.account_key.lower(), s.account_label.lower(), s.institution.lower(), _part_name(s).lower()} - {""}]
            if len(idx) != 1:
                errors.append(f"--account {spec!r}: " + ("use KEY=ACCOUNT; this PDF holds several statements"
                              if not sep else f"{key!r} matches {len(idx)} of the statements in this PDF"))
                continue
        acct = st.find_account(name)
        if acct is None:
            errors.append(f"no account {name!r}. See: python -m checksum accounts list")
        else:
            targets[idx[0]] = acct
    if len(stmts) > 1:  # unnamed sub-accounts: match on last4 == printed id
        accounts = st.accounts()
        for i, s in enumerate(stmts):
            aid = suggest_account(accounts, s) if i not in targets and s.account_key else None
            if aid is not None:
                targets[i] = st.account(aid)
    return targets, errors


def cmd_import(a) -> int:
    try:
        stmts = parse_pdf_all(a.pdf)
    except NoParserError as e:
        print(f"ERROR: {e}\nTry: python -m checksum suggest {a.pdf} --install", file=sys.stderr)
        return 2
    except ParseError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    failed = False
    with _store() as st:
        targets, errors = _resolve_targets(st, stmts, a.account or [])
        for e in errors:
            print(f"ERROR: {e}", file=sys.stderr)
        if errors:
            return 2
        if not targets:
            names = "\n".join(f"  {s.account_key or '-':>6}  {_part_name(s)}" for s in stmts)
            print("ERROR: no account given. Use --account ACCOUNT" + (
                  f", or --account KEY=ACCOUNT per statement:\n{names}" if len(stmts) > 1 else ""), file=sys.stderr)
            return 2
        for i, stmt in enumerate(stmts):
            acct = targets.get(i)
            name = _part_name(stmt)
            if acct is None:
                print(f"SKIPPED: {name} (no account given)")
                continue
            try:
                r = st.import_statement(acct.id, stmt, replace=a.replace)
            except AlreadyImported as e:
                print(f"ERROR: {name}: {e} Use --replace to import it again.", file=sys.stderr)
                failed = True
                continue
            except (ImportRejected, StoreError) as e:
                print(f"REJECTED: {name}: {e}", file=sys.stderr)
                failed = True
                continue
            print(f"Imported {r.new} new transaction(s) from {name} into {acct.name!r} "
                  f"({stmt.period_start} to {stmt.period_end}).")
            for w in r.warnings:
                print(f"WARN: {w}")
    return 1 if failed else 0


def cmd_import_folder(a) -> int:
    from .bulk import import_folder

    if a.create_accounts and not a.owner:
        print("ERROR: --create-accounts needs --owner (me, partner or joint) for the new accounts", file=sys.stderr)
        return 2
    with _store() as st:
        try:
            results = import_folder(st, Path(a.folder), create_owner=a.owner if a.create_accounts else None,
                                    dry_run=a.dry_run, replace=a.replace)
        except StoreError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 2
    for r in results:
        into = f" -> {r.account}" if r.account else ""
        print(f"{r.status.upper():<17} {r.statement or r.file}{into}" + (f"  ({r.detail})" if r.detail else ""))
    order = ("imported", "would import", "would replace", "already imported", "rejected", "no account", "unreadable")
    counts = {s: sum(r.status == s for r in results) for s in order}
    print("\n" + ", ".join(f"{n} {s}" for s, n in counts.items() if n) if results else "No statement PDFs found.")
    if a.dry_run:
        print("Dry run: nothing was written.")
    return 1 if any(r.status in ("rejected", "unreadable", "no account") for r in results) else 0


def cmd_reset(a) -> int:
    from .store import reset_database

    path = db_path()
    if not path.exists():
        print(f"Nothing to reset: {path} does not exist.")
        return 0
    with _store() as st:
        c = lambda sql: st.conn.execute(sql).fetchone()[0]
        summary = (f"{c('SELECT COUNT(*) FROM accounts')} account(s), {c('SELECT COUNT(*) FROM statements')} statement(s), "
                   f"{c('SELECT COUNT(*) FROM bank_txns')} transaction(s), {c('SELECT COUNT(*) FROM sheet_entries')} "
                   "spending-log entries")
    print(f"This permanently deletes {path}\n  ({summary}).\nYour config.toml is kept. "
          "Statement PDFs and the spreadsheet are untouched; re-import and re-sync to rebuild.")
    if not a.yes:
        if not sys.stdin.isatty():
            print("ERROR: not a terminal; pass --yes to confirm.", file=sys.stderr)
            return 2
        if input('Type "reset" to confirm: ').strip() != "reset":
            print("Cancelled; nothing was deleted.")
            return 1
    for p in reset_database(path):
        print(f"Deleted {p}")
    return 0


def cmd_backup(a) -> int:
    import getpass

    from . import backup as bk
    from .config import load_backup_offsite, set_backup_offsite
    from .paths import data_dir

    home = data_dir()
    if a.set_passphrase:
        print("This passphrase encrypts your off-laptop backups. Without it they can't be opened, so keep it in your\n"
              "password manager too. It's stored in this computer's keychain for automatic backups.")
        first = getpass.getpass("New passphrase: ")
        if getpass.getpass("Again: ") != first:
            print("ERROR: they don't match; nothing changed.", file=sys.stderr)
            return 1
        try:
            bk.set_passphrase(first)
        except bk.BackupError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1
        print("Saved to the keychain.")
        return 0
    if a.offsite:
        folder = Path(a.offsite).expanduser()
        if not folder.is_dir():
            print(f"ERROR: {folder} isn't a folder (create it first, e.g. inside Google Drive's My Drive).", file=sys.stderr)
            return 1
        print(f"Off-laptop backups will go to {folder} (written to {set_backup_offsite(str(folder))}).")
        return 0
    offsite = load_backup_offsite()
    if a.status:
        st = bk.read_status(home)
        loc, off = st.get("local", {}), st.get("offsite", {})
        print(f"Local copies:      {home / 'backups'}  last: {loc.get('at', 'never')}  ({len(bk.backups_in(home / 'backups'))} kept)")
        print(f"Off-laptop copies: {offsite or 'not set up (checksum backup --offsite FOLDER)'}"
              + (f"  last: {off.get('at', 'never')}  ({len(bk.backups_in(offsite))} kept)" if offsite else ""))
        print(f"Passphrase:        {'in the keychain' if bk.get_passphrase() else 'not set (checksum backup --set-passphrase)'}")
        for level, text in bk.health(home, offsite):
            print(f"{level.upper()}: {text}")
        return 0
    try:
        st = bk.run(db_path(), home, offsite)
    except bk.BackupError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    m = st["local"]["manifest"]["counts"]
    print(f"Backed up {m.get('statements', 0)} statement(s), {m.get('bank_txns', 0)} transaction(s), "
          f"{m.get('sheet_entries', 0)} spending-log entries to {home / 'backups' / st['local']['file']}")
    off = st.get("offsite", {})
    if offsite and off.get("error"):
        print(f"ERROR: off-laptop copy failed: {off['error']}", file=sys.stderr)
        return 1
    if offsite:
        print(f"Encrypted off-laptop copy: {offsite / off['file']} (checked by decrypting it)")
    else:
        print("No off-laptop copy: set one up with `checksum backup --offsite FOLDER`.")
    return 0


def cmd_restore(a) -> int:
    import getpass

    from . import backup as bk

    src = Path(a.backup).expanduser()
    if not src.is_file():
        print(f"ERROR: {src} isn't a file.", file=sys.stderr)
        return 2
    pp = None
    if src.suffix == ".ckb" and not bk.get_passphrase():
        pp = getpass.getpass("Backup passphrase: ")
    try:
        manifest, ready = bk.open_backup(src, pp)
    except bk.BackupError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    ready.unlink(missing_ok=True)
    ready.parent.rmdir()
    c = manifest.get("counts", {})
    print(f"Backup made {manifest.get('created')}, schema v{manifest.get('schema')}: {c.get('accounts', 0)} account(s), "
          f"{c.get('statements', 0)} statement(s), {c.get('bank_txns', 0)} transaction(s), "
          f"{c.get('sheet_entries', 0)} spending-log entries.")
    print(f"This replaces {db_path()}; the current database is kept next to it. Stop `checksum serve` first.")
    if not a.yes:
        if not sys.stdin.isatty():
            print("ERROR: not a terminal; pass --yes to confirm.", file=sys.stderr)
            return 2
        if input('Type "restore" to confirm: ').strip() != "restore":
            print("Cancelled; nothing changed.")
            return 1
    try:
        _, aside = bk.restore(src, db_path(), pp)
    except bk.BackupError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    print(f"Restored.{f' The previous database is at {aside}.' if aside else ''}")
    return 0


def cmd_sheet_init(a) -> int:
    try:
        path = write_template()
    except ConfigError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    print(f"Wrote {path}\nEdit it (choose csv or google, then fill in the location), then run: python -m checksum sheet sync")
    return 0


def cmd_sheet_sync(a) -> int:
    from .sheets import SourceError, build_source, check_key_file, sync_sheet

    try:
        cfg = load_sheet_config()
        if cfg.source == "google":
            for w in check_key_file(cfg.credentials_file):
                print(f"WARN: {w}", file=sys.stderr)
        source = build_source(cfg)
        with _store() as st:
            report = sync_sheet(source, st, cfg, force=a.force)
    except ConfigError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    except SourceError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    for r in report.results:
        extra = f"  {r.errors} error(s), {r.warnings} warning(s)" if (r.errors or r.warnings) else ""
        print(f"{r.tab:<18} {r.status:<10} {r.entries:>4} entries{extra}{('  ' + r.message) if r.message else ''}")
    if report.ignored_tabs:
        print(f"Ignored (not month tabs): {', '.join(report.ignored_tabs)}")
    for t in report.missing_tabs:
        print(f"WARN: {t!r} was synced before but is no longer in the sheet; its stored entries were kept.")
    for n in report.notes:
        print(f"WARN: {n}")
    if any(r.errors or r.warnings for r in report.results):
        print("Review problems with: python -m checksum sheet problems")
    return 0 if report.ok else 1


def cmd_sheet_tabs(a) -> int:
    with _store() as st:
        tabs = st.sheet_tabs()
        last = st.last_sync()
    if not tabs:
        print("Nothing synced yet. Run: python -m checksum sheet sync")
    for t in tabs:
        print(f"{t['tab']:<18} {t['year']}-{t['month']:02d}  {t['entries']:>4} entries  {t['errors']} error(s)  "
              f"{t['warnings']} warning(s)  synced {t['synced_at']}")
    if last:
        print(f"Last sync: {last['finished_at']} ({'ok' if last['ok'] else 'FAILED'}) from {last['source']}")
    return 0


def cmd_sheet_problems(a) -> int:
    with _store() as st:
        rows = st.sheet_problems(a.tab, limit=a.limit)
    rows = [r for r in rows if r["severity"] == "error"] if a.errors_only else rows
    if not rows:
        print("No problems recorded.")
    for r in rows:
        where = f"row {r['row_number']}" if r["row_number"] else "tab"
        print(f"{r['severity'].upper():<7} {r['tab']} {where}: {r['message']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="checksum")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("parse", help="parse and validate a statement PDF (exit 0 ok, 1 rejected, 2 no parser)")
    p.add_argument("pdf")
    p.add_argument("--show", action="store_true", help="print parsed transactions")
    p.add_argument("--dump-text", action="store_true", help="print extracted lines")
    p.set_defaults(fn=cmd_parse)

    p = sub.add_parser("suggest", help="draft an institution config from a statement PDF")
    p.add_argument("pdf")
    p.add_argument("--name", help="institution name (default: guessed from the PDF)")
    p.add_argument("--install", action="store_true", help="write checksum/institutions/local_<name>.py")
    p.add_argument("--force", action="store_true", help="overwrite an existing local config")
    p.set_defaults(fn=cmd_suggest)

    p = sub.add_parser("serve", help="run the local web UI (127.0.0.1 only)")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--open", action="store_true", help="also open the URL in your browser (off by default: an "
                   "already-open tab keeps working after a restart, so just refresh it)")
    p.add_argument("--no-browser", action="store_true", help=argparse.SUPPRESS)  # the old default; now a no-op
    p.add_argument("--new-token", action="store_true", help="replace the access token (signs out every open tab)")
    p.add_argument("--reload", action="store_true",
                   help="restart automatically when code, templates or styles change (for development)")
    p.set_defaults(fn=cmd_serve)

    p = sub.add_parser("accounts", help="manage bank/card accounts (who owns what)")
    asub = p.add_subparsers(dest="acmd", required=True)
    q = asub.add_parser("add", help="add an account")
    q.add_argument("name", help='e.g. "Joint checking" (unique; never put a full account number here)')
    q.add_argument("--institution", required=True)
    q.add_argument("--kind", required=True, choices=["bank", "card"])
    q.add_argument("--owner", required=True, choices=["me", "partner", "joint"])
    q.add_argument("--last4", help="last four digits, optional")
    q.set_defaults(fn=cmd_accounts_add)
    q = asub.add_parser("edit", help="change an account's name, institution, type, owner or last4")
    q.add_argument("account", help="account name or id")
    q.add_argument("--name")
    q.add_argument("--institution", help="as statements are read, e.g. 'Maple Credit Union' (see: parse PDF)")
    q.add_argument("--kind", choices=["bank", "card"])
    q.add_argument("--owner", choices=["me", "partner", "joint"])
    q.add_argument("--last4", help='last four digits (a credit-union share id like 0001); "" clears it')
    q.set_defaults(fn=cmd_accounts_edit)
    q = asub.add_parser("list", help="list accounts")
    q.set_defaults(fn=cmd_accounts_list)

    p = sub.add_parser("import", help="parse a statement PDF and store it (only if its balances tie out)")
    p.add_argument("pdf")
    p.add_argument("--account", action="append", metavar="[KEY=]ACCOUNT",
                   help="account name or id; for a PDF holding several statements, KEY=ACCOUNT per statement (KEY is "
                        "the printed account id or name, e.g. 0001=Checking). Repeatable. Sub-accounts not named are "
                        "matched to an account whose last4 is their id, or skipped")
    p.add_argument("--replace", action="store_true", help="re-import a period that is already stored")
    p.set_defaults(fn=cmd_import)

    p = sub.add_parser("reset", help="delete the local database (accounts, statements, synced sheet) and start fresh")
    p.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    p.set_defaults(fn=cmd_reset)

    p = sub.add_parser("backup", help="back up the database now (local copy, plus an encrypted off-laptop copy if set up)")
    p.add_argument("--status", action="store_true", help="show when backups last ran and where they are")
    p.add_argument("--set-passphrase", action="store_true", help="set the passphrase for encrypted off-laptop backups")
    p.add_argument("--offsite", metavar="FOLDER", help="use this folder (e.g. in Google Drive) for off-laptop backups")
    p.set_defaults(fn=cmd_backup)

    p = sub.add_parser("restore", help="replace the database with a backup (a local .db or an encrypted .ckb)")
    p.add_argument("backup")
    p.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    p.set_defaults(fn=cmd_restore)

    p = sub.add_parser("import-folder", help="import every statement PDF in a folder into the matching accounts")
    p.add_argument("folder")
    p.add_argument("--create-accounts", action="store_true",
                   help="create an account for each statement that ties out but has none yet (needs --owner)")
    p.add_argument("--owner", choices=["me", "partner", "joint"], help="owner for accounts created by --create-accounts")
    p.add_argument("--dry-run", action="store_true", help="show what would happen; write nothing")
    p.add_argument("--replace", action="store_true", help="re-import periods that are already stored")
    p.set_defaults(fn=cmd_import_folder)

    p = sub.add_parser("sheet", help="read your Google Sheets (or CSV) spending log")
    ssub = p.add_subparsers(dest="scmd", required=True)
    q = ssub.add_parser("init", help="create a starter config.toml in the private data folder")
    q.set_defaults(fn=cmd_sheet_init)
    q = ssub.add_parser("sync", help="read the monthly tabs and store their entries")
    q.add_argument("--force", action="store_true", help="re-parse tabs even if their content is unchanged")
    q.set_defaults(fn=cmd_sheet_sync)
    q = ssub.add_parser("tabs", help="show synced tabs")
    q.set_defaults(fn=cmd_sheet_tabs)
    q = ssub.add_parser("problems", help="show rows that couldn't be read or look suspicious")
    q.add_argument("tab", nargs="?")
    q.add_argument("--errors-only", action="store_true")
    q.add_argument("--limit", type=int, default=200)
    q.set_defaults(fn=cmd_sheet_problems)

    a = ap.parse_args(argv)
    return a.fn(a)
