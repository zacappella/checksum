"""Backups of the database: consistent local copies, and password-encrypted copies in a folder off the laptop (for
example the Google Drive folder that Google Drive for desktop keeps in sync).

Why: statements can be re-imported from their PDFs, but what you typed into Checksum (categories, merges, buckets,
review decisions, and spending-log entries) exists nowhere else.

- Copies are made with SQLite's backup API, never by copying the live file (which can catch a half-written page), and
  each is checked (integrity, schema version) before it counts.
- Off-laptop copies are encrypted with AES-256-GCM under a key derived from your passphrase with scrypt; the file
  carries its own salt and nonce, and GCM authenticates everything, so a wrong passphrase or a damaged file is
  refused rather than restored. Each one is decrypted again right after writing, to prove it restores.
- The passphrase lives in the OS keychain (macOS Keychain; the Secret Service keyring on Linux), so automatic backups
  don't need you. Lose it and the off-laptop copies can't be opened: keep it in your password manager too.
- Kept: the 5 newest copies, plus one per day for 7 days, one per week for 4 weeks and one per month for 12 months.
- A failure is recorded in status.json (shown on the Overview until a backup works) and, with its traceback, in
  backup.log.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
import traceback
import zlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

MAGIC = b"CHECKSUM-BACKUP\x01"
KEYRING_SERVICE = "Checksum backups"
KEYRING_USER = "passphrase"
MIN_PASSPHRASE = 12
DUE_AFTER = timedelta(hours=24)
STALE_AFTER = timedelta(days=2)
RETRY_AFTER = timedelta(hours=1)  # after a failed automatic backup, so a lasting problem isn't hit on every page
LOG_MAX = 256 * 1024  # bytes; a longer log loses its oldest half
_NAME = re.compile(r"^checksum-(\d{8}-\d{6})\.(db|ckb)$")


class BackupError(Exception):
    pass


@dataclass
class Snapshot:
    path: Path
    manifest: dict


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(t: datetime) -> str:
    return t.strftime("%Y%m%d-%H%M%S")


def _private(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


# ---------- the passphrase (OS keychain) ----------

def get_passphrase() -> str | None:
    try:
        import keyring
    except ImportError:
        return None
    try:
        return keyring.get_password(KEYRING_SERVICE, KEYRING_USER)
    except Exception:  # no keyring backend (e.g. a headless Linux session)
        return None


def set_passphrase(passphrase: str) -> None:
    if len(passphrase) < MIN_PASSPHRASE:
        raise BackupError(f"Use at least {MIN_PASSPHRASE} characters.")
    try:
        import keyring
    except ImportError:
        raise BackupError('Encrypted backups need the "backup" extra: pip install -e ".[backup]"')
    keyring.set_password(KEYRING_SERVICE, KEYRING_USER, passphrase)


# ---------- copies ----------

def _manifest(conn: sqlite3.Connection) -> dict:
    count = lambda table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: E731 (fixed names)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    return dict(created=_now().isoformat(timespec="seconds"),
                schema=conn.execute("PRAGMA user_version").fetchone()[0],
                counts={t: count(t) for t in ("accounts", "statements", "bank_txns", "log_entries", "bills", "sheet_entries",
                                              "merchant_categories", "txn_categories", "category_merges", "vendor_merges",
                                              "recon_reviews", "sheet_reviews")
                        if t in tables})


def describe(counts: dict) -> str:
    """What a database holds, in words: "107 statement(s), 1882 transaction(s), 43 Checksum log entries, 13 bill(s),
    655 spreadsheet rows". Parts a backup from before they existed doesn't have are left out."""
    parts = [f"{counts.get('statements', 0)} statement(s)", f"{counts.get('bank_txns', 0)} transaction(s)"]
    if "log_entries" in counts:
        parts.append(f"{counts['log_entries']} Checksum log entr{'y' if counts['log_entries'] == 1 else 'ies'}")
    if "bills" in counts:
        parts.append(f"{counts['bills']} bill(s)")
    parts.append(f"{counts.get('sheet_entries', 0)} spreadsheet row(s)")
    return ", ".join(parts)


def verify(db_file: Path) -> dict:
    """Open a copy, check its integrity, and return its manifest. Raises BackupError if it isn't sound."""
    try:
        conn = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
        try:
            ok = conn.execute("PRAGMA integrity_check").fetchone()[0]
            if ok != "ok":
                raise BackupError(f"integrity check failed: {ok}")
            return _manifest(conn)
        finally:
            conn.close()
    except sqlite3.DatabaseError as e:
        raise BackupError(f"not a readable database: {e}")


def snapshot(db_file: Path, dest: Path) -> Snapshot:
    """A consistent copy of the live database at `dest` (0600), checked."""
    if not db_file.exists():
        raise BackupError(f"{db_file} doesn't exist")
    from .paths import ensure_private_dir

    ensure_private_dir(dest.parent)
    tmp = dest.with_suffix(dest.suffix + ".part")
    src = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
    out = sqlite3.connect(tmp)
    try:
        src.backup(out)
    finally:
        out.close()
        src.close()
    _private(tmp)
    manifest = verify(tmp)
    os.replace(tmp, dest)
    return Snapshot(dest, manifest)


def encrypt(db_bytes: bytes, manifest: dict, passphrase: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

    salt, nonce = os.urandom(16), os.urandom(12)
    key = Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(passphrase.encode())
    meta = json.dumps(dict(manifest, sha256=hashlib.sha256(db_bytes).hexdigest())).encode()
    plain = len(meta).to_bytes(4, "big") + meta + zlib.compress(db_bytes, 6)
    return MAGIC + salt + nonce + AESGCM(key).encrypt(nonce, plain, MAGIC)


def decrypt(blob: bytes, passphrase: str) -> tuple[dict, bytes]:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

    if not blob.startswith(MAGIC) or len(blob) < len(MAGIC) + 28 + 16:
        raise BackupError("not a Checksum backup")
    off = len(MAGIC)
    salt, nonce, ct = blob[off:off + 16], blob[off + 16:off + 28], blob[off + 28:]
    key = Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(passphrase.encode())
    try:
        plain = AESGCM(key).decrypt(nonce, ct, MAGIC)
    except InvalidTag:
        raise BackupError("wrong passphrase, or the file is damaged")
    n = int.from_bytes(plain[:4], "big")
    meta = json.loads(plain[4:4 + n])
    db = zlib.decompress(plain[4 + n:])
    if hashlib.sha256(db).hexdigest() != meta.get("sha256"):
        raise BackupError("the backup's contents don't match its checksum")
    return meta, db


# ---------- keeping the right copies ----------

def backups_in(folder: Path) -> list[tuple[datetime, Path]]:
    if not folder or not folder.is_dir():
        return []
    out = []
    for p in folder.iterdir():
        m = _NAME.match(p.name)
        if m:
            out.append((datetime.strptime(m.group(1), "%Y%m%d-%H%M%S").replace(tzinfo=timezone.utc), p))
    return sorted(out)


KEEP_NEWEST = 5  # however close together (several backups in one day all stay until they're older than these)


def to_keep(stamps: list[datetime], now: datetime) -> set[datetime]:
    """The 5 newest, then the newest of each of the last 7 days, 4 weeks and 12 months."""
    keep = set(stamps[-KEEP_NEWEST:])
    for period, n, key in ((timedelta(days=1), 7, lambda t: t.date()),
                           (timedelta(weeks=1), 4, lambda t: t.isocalendar()[:2]),
                           (timedelta(days=31), 12, lambda t: (t.year, t.month))):
        seen = {}
        for t in stamps:
            if now - t <= period * n:
                seen[key(t)] = t  # sorted, so the newest in each bucket wins
        keep |= set(seen.values())
    return keep


def prune(folder: Path, now: datetime | None = None) -> list[Path]:
    found = backups_in(folder)
    keep = to_keep([t for t, _ in found], now or _now())
    removed = []
    for t, p in found:
        if t not in keep:
            p.unlink(missing_ok=True)
            removed.append(p)
    return removed


# ---------- running a backup ----------

def status_file(home: Path) -> Path:
    return home / "backups" / "status.json"


def read_status(home: Path) -> dict:
    try:
        return json.loads(status_file(home).read_text())
    except (OSError, ValueError):
        return {}


def _write_status(home: Path, st: dict) -> None:
    from .paths import ensure_private_dir

    f = status_file(home)
    ensure_private_dir(f.parent)
    f.write_text(json.dumps(st, indent=2))
    _private(f)


def log_file(home: Path) -> Path:
    return home / "backups" / "backup.log"


def _reason(e: BaseException) -> str:
    """One line for the Overview. Updating Python deletes the files a running Checksum still loads from, and the error
    that causes (a missing standard module) doesn't say what to do about it."""
    text = str(e) if isinstance(e, BackupError) else f"{type(e).__name__}: {e}"
    if not Path(os.__file__).exists():
        text += " (Python was updated or removed while Checksum was running: restart Checksum)"
    return text


def _log_failure(home: Path, what: str, e: BaseException, now: datetime) -> None:
    """Append the reason, the Python in use and the traceback to backup.log. Never raises: it runs while handling
    another error."""
    from .paths import ensure_private_dir

    try:
        f = log_file(home)
        ensure_private_dir(f.parent)
        if f.exists() and f.stat().st_size > LOG_MAX:
            f.write_bytes(f.read_bytes()[-LOG_MAX // 2:])
        with open(f, "a", encoding="utf-8") as out:
            _private(f)
            out.write(f"=== {now.isoformat(timespec='seconds')} {what} failed: {_reason(e)}\n"
                      f"Python {sys.version.split()[0]}, process {os.getpid()}, library {os.path.dirname(os.__file__)}\n"
                      f"{''.join(traceback.format_exception(e))}\n")
    except Exception as err:
        print(f"Couldn't write the backup log: {err}", file=sys.stderr)


def record_failure(home: Path, e: BaseException, now: datetime | None = None) -> None:
    """Remember that a backup failed outright, for the Overview and the log; the next one that works clears it."""
    now = now or _now()
    _log_failure(home, "backup", e, now)
    try:
        _write_status(home, dict(read_status(home), failure=dict(at=now.isoformat(timespec="seconds"), error=_reason(e))))
    except OSError as err:
        print(f"Couldn't record the failed backup: {err}", file=sys.stderr)


def due(home: Path, now: datetime | None = None) -> bool:
    last = read_status(home).get("local", {}).get("at")
    return not last or (now or _now()) - datetime.fromisoformat(last) >= DUE_AFTER


def run(db_file: Path, home: Path, offsite: Path | None, passphrase: str | None = None) -> dict:
    """Make a local copy, and an encrypted off-laptop copy if a folder is set. Returns (and records) the status;
    a failed off-laptop copy is recorded, not raised, so the local copy still counts. Any other failure is recorded
    and raised."""
    try:
        return _run(db_file, home, offsite, passphrase)
    except Exception as e:
        record_failure(home, e)
        raise


def _run(db_file: Path, home: Path, offsite: Path | None, passphrase: str | None) -> dict:
    now = _now()
    st = read_status(home)
    local_dir = home / "backups"
    snap = snapshot(db_file, local_dir / f"checksum-{_stamp(now)}.db")
    prune(local_dir, now)
    st["local"] = dict(at=now.isoformat(timespec="seconds"), file=snap.path.name, manifest=snap.manifest)
    if offsite is None:
        st["offsite"] = dict(st.get("offsite", {}), configured=False, error=None)
    else:
        try:
            if not offsite.is_dir():
                raise BackupError(f"the off-laptop folder {offsite} isn't there (is the drive or Google Drive running?)")
            pp = passphrase or get_passphrase()
            if not pp:
                raise BackupError("no passphrase set: run `checksum backup --set-passphrase`")
            db_bytes = snap.path.read_bytes()
            blob = encrypt(db_bytes, snap.manifest, pp)
            meta, back = decrypt(blob, pp)  # prove it restores before trusting it
            if back != db_bytes:
                raise BackupError("the encrypted copy didn't decrypt to the same database")
            dest = offsite / f"checksum-{_stamp(now)}.ckb"
            tmp = dest.with_name(dest.name + ".part")
            tmp.write_bytes(blob)
            _private(tmp)
            os.replace(tmp, dest)
            prune(offsite, now)
            st["offsite"] = dict(configured=True, at=now.isoformat(timespec="seconds"), file=dest.name,
                                 folder=str(offsite), error=None)
        except Exception as e:  # recorded and shown on the Overview
            _log_failure(home, "off-laptop copy", e, now)
            st["offsite"] = dict(st.get("offsite", {}), configured=True, folder=str(offsite),
                                 error=_reason(e),
                                 failed_at=now.isoformat(timespec="seconds"))
    st.pop("failure", None)
    _write_status(home, st)
    return st


def health(home: Path, offsite: Path | None, now: datetime | None = None) -> list[tuple[str, str]]:
    """What the Overview should say about backups: [(level, text)], empty when all is well."""
    now = now or _now()
    st = read_status(home)
    out = []
    if st.get("failure"):
        out.append(("bad", f"The last backup failed: {st['failure']['error']}. Details are in {log_file(home)}."))
    local = st.get("local", {}).get("at")
    if not local:
        out.append(("warn", "No backup has been made yet."))
    elif now - datetime.fromisoformat(local) > STALE_AFTER:
        out.append(("warn", f"The last backup is {(now - datetime.fromisoformat(local)).days} days old."))
    if offsite is None:
        out.append(("info", "Off-laptop backups aren't set up: a lost or broken laptop would lose what you typed into Checksum."))
    else:
        off = st.get("offsite", {})
        if off.get("error") and (not off.get("at") or off.get("failed_at", "") > off.get("at", "")):
            out.append(("bad", f"The last off-laptop backup failed: {off['error']}. Details are in {log_file(home)}."))
        elif not off.get("at"):
            out.append(("warn", "No off-laptop backup has been made yet."))
        elif now - datetime.fromisoformat(off["at"]) > STALE_AFTER:
            out.append(("warn", f"The last off-laptop backup is {(now - datetime.fromisoformat(off['at'])).days} days old."))
    return out


# ---------- restoring ----------

def open_backup(path: Path, passphrase: str | None = None) -> tuple[dict, Path]:
    """A checked, ready-to-use database file from a backup (a local .db, or an encrypted .ckb), in a private
    temporary folder, and its manifest."""
    if path.suffix == ".ckb":
        pp = passphrase or get_passphrase()
        if not pp:
            raise BackupError("this backup is encrypted: give its passphrase")
        _, db = decrypt(path.read_bytes(), pp)
    else:
        db = path.read_bytes()
    tmpdir = Path(tempfile.mkdtemp(prefix="checksum-restore-"))  # mkdtemp makes it private (0700)
    out = tmpdir / "checksum.db"
    try:
        out.write_bytes(db)
        _private(out)
        return verify(out), out
    except BaseException:
        out.unlink(missing_ok=True)
        tmpdir.rmdir()
        raise


def restore(path: Path, db_file: Path, passphrase: str | None = None) -> tuple[dict, Path | None]:
    """Replace the database with the backup. The current database is kept next to it (…before-restore-<time>).
    Returns the restored manifest and where the old database went."""
    manifest, ready = open_backup(path, passphrase)
    aside = None
    if db_file.exists():
        aside = db_file.with_name(f"{db_file.name}.before-restore-{_stamp(_now())}")
        os.replace(db_file, aside)
    for extra in ("-wal", "-shm"):  # a stale journal must not be applied to the restored file
        Path(f"{db_file}{extra}").unlink(missing_ok=True)
    os.replace(ready, db_file)
    _private(db_file)
    ready.parent.rmdir()
    return manifest, aside
