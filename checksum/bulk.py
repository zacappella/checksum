"""Import every statement PDF in a folder. Each statement goes to the stored account it belongs to (same institution,
same last-4 for sub-accounts); only statements whose balances tie out are stored, and re-running is safe."""
from __future__ import annotations

import errno
import sys
from dataclasses import dataclass
from pathlib import Path

from .models import NoParserError, ParsedStatement, ParseError
from .registry import parse_pdf_all
from .store import AlreadyImported, ImportRejected, Store, StoreError, default_account_name, suggest_account
from .validate import validate


@dataclass
class Outcome:
    file: str
    statement: str  # "Maple CU: CHECKING (ID 0001) 2026-07-01..2026-07-31", or "" when the file couldn't be parsed
    status: str  # imported | would import | already imported | rejected | no account | unreadable
    detail: str = ""
    account: str = ""


def describe(stmt: ParsedStatement) -> str:
    label = f"{stmt.account_label} (ID {stmt.account_key})" if stmt.account_key else stmt.account_label
    name = f"{stmt.institution}: {label}" if label else stmt.institution
    return f"{name} {stmt.period_start}..{stmt.period_end}"


def _unreadable(folder: Path, e: OSError) -> str:
    """Why a folder can't be listed. macOS privacy protection (Documents, Desktop, Downloads, cloud drives) refuses
    with EPERM, whatever the folder's own permissions say; it's granted to the app Checksum was started from."""
    if sys.platform == "darwin" and e.errno == errno.EPERM:
        return (f"macOS isn't letting Checksum read {folder}. In System Settings > Privacy & Security > Files & Folders, "
                "turn on the folder for the app you started Checksum from (Terminal, iTerm, ...), then quit and reopen "
                "that app and start Checksum again")
    return f"{folder} can't be read: {e.strerror or e}"


def import_folder(store: Store, folder: Path, *, create_owner: str | None = None, dry_run: bool = False,
                  replace: bool = False) -> list[Outcome]:
    """create_owner: create an account (with that owner) for any statement that ties out but has no account yet."""
    folder = Path(folder).expanduser()
    if not folder.is_dir():
        raise StoreError(f"{folder} is not a folder")
    out: list[Outcome] = []
    found: list[tuple[str, ParsedStatement]] = []
    try:
        pdfs = sorted(p for p in folder.iterdir() if p.suffix.lower() == ".pdf" and p.is_file())
    except OSError as e:
        raise StoreError(_unreadable(folder, e)) from e
    for pdf in pdfs:
        try:
            found += [(pdf.name, s) for s in parse_pdf_all(pdf)]
        except NoParserError:
            out.append(Outcome(pdf.name, "", "unreadable", "no institution config matches it (try `suggest`)"))
        except ParseError as e:
            out.append(Outcome(pdf.name, "", "unreadable", str(e)))
        except Exception as e:  # damaged / encrypted PDF: report it, keep going with the others
            out.append(Outcome(pdf.name, "", "unreadable", f"could not read the PDF ({type(e).__name__})"))

    # Oldest first, so each import's continuity check sees the month before it.
    found.sort(key=lambda fs: (fs[1].period_start or fs[1].period_end or 0, fs[0]))
    planned: dict[str, str] = {}  # dry run: accounts that would be created, name -> institution
    for name, stmt in found:
        rep = validate(stmt)
        what = describe(stmt)
        if not rep.ok:
            out.append(Outcome(name, what, "rejected", "; ".join(rep.problems)))
            continue
        accounts = store.accounts()
        aid = suggest_account(accounts, stmt, strict=True)
        acct = store.account(aid) if aid is not None else None
        if acct is None and create_owner:
            new_name = default_account_name(stmt)
            if dry_run:
                planned[new_name] = stmt.institution
                out.append(Outcome(name, what, "would import", f"into a new account {new_name!r}", new_name))
                continue
            try:
                acct = store.create_account(new_name, stmt.institution, stmt.kind.value, create_owner,
                                            stmt.account_key[-4:] or None)
            except StoreError as e:
                out.append(Outcome(name, what, "no account", f"could not create {new_name!r}: {e}"))
                continue
        if acct is None:
            same = [a for a in accounts if a.kind == stmt.kind.value
                    and a.institution.strip().lower() == stmt.institution.strip().lower()]
            hint = (f"several {stmt.institution!r} accounts could match; give them last-4s" if len(same) > 1 else
                    f"no {stmt.kind.value} account with institution {stmt.institution!r}"
                    + (f" and last-4 {stmt.account_key[-4:]}" if stmt.account_key else "")
                    + " (use --create-accounts, or add one)")
            out.append(Outcome(name, what, "no account", hint))
            continue
        if dry_run:
            if store.has_statement(acct.id, stmt):
                out.append(Outcome(name, what, "would replace" if replace else "already imported", "", acct.name))
            else:
                out.append(Outcome(name, what, "would import", "", acct.name))
            continue
        try:
            r = store.import_statement(acct.id, stmt, replace=replace)
        except AlreadyImported:
            out.append(Outcome(name, what, "already imported", "", acct.name))
            continue
        except (ImportRejected, StoreError) as e:
            out.append(Outcome(name, what, "rejected", str(e), acct.name))
            continue
        out.append(Outcome(name, what, "imported", f"{r.new} new transaction(s)" +
                           "".join(f"; {w}" for w in r.warnings), acct.name))
    return out
