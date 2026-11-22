#!/usr/bin/env python3
"""apply_drop: apply a downloaded tarball or git patch to a project, then delete the download.

    python3 scripts/apply_drop.py                        # newest checksum* drop in ~/Downloads (asks first)
    python3 scripts/apply_drop.py ~/Downloads/x.tar.gz   # a specific file
    python3 scripts/apply_drop.py x.patch --dest ~/projects/checksum
    python3 scripts/apply_drop.py x.tar.gz --dry-run     # show what would change, touch nothing

The kind of file is detected from its CONTENT, not its extension (browsers rename
downloads). The download is deleted only after everything applied successfully.
Standard library only. Exit codes: 0 ok, 1 failed/refused, 2 nothing to do.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

DEFAULT_GLOBS = ("checksum*.tar.gz", "checksum*.tgz", "checksum*.tar", "checksum*.patch", "checksum*.diff")


class DropError(Exception):
    """A reason to stop. Nothing has been changed and the download is kept."""


# ---------- helpers ----------

def git(dest: Path, *args: str, check: bool = True, input: bytes | None = None) -> subprocess.CompletedProcess:
    try:
        r = subprocess.run(["git", "-C", str(dest), *args], capture_output=True, input=input)
    except FileNotFoundError:
        raise DropError("git is not installed or not on PATH")
    if check and r.returncode != 0:
        raise DropError(f"git {' '.join(args)} failed:\n{r.stderr.decode(errors='replace').strip()}")
    return r


def is_git_repo(dest: Path) -> bool:
    try:
        return git(dest, "rev-parse", "--is-inside-work-tree", check=False).stdout.strip() == b"true"
    except DropError:
        return False


def default_dest() -> Path:
    try:
        r = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True)
        if r.returncode == 0:
            return Path(r.stdout.decode().strip())
    except FileNotFoundError:
        pass
    return Path.cwd()


def detect_kind(path: Path) -> str:
    if tarfile.is_tarfile(path):  # handles .tar, .tar.gz, .tar.bz2, .tar.xz regardless of name
        return "tar"
    head = path.read_bytes()[:1_000_000].decode("utf-8", errors="replace")
    lines = head.splitlines()
    if any(l.startswith("diff --git ") for l in lines) or (
        any(l.startswith("--- ") for l in lines) and any(l.startswith("+++ ") for l in lines)
    ):
        return "patch"
    raise DropError(f"{path.name} is neither a tar archive nor a patch")


def find_latest_drop(downloads: Path, globs: tuple[str, ...]) -> Path:
    found = {p for g in globs for p in downloads.glob(g) if p.is_file()}
    if not found:
        raise DropError(f"no files matching {', '.join(globs)} in {downloads}")
    return max(found, key=lambda p: p.stat().st_mtime)


# ---------- tar ----------

def safe_members(tf: tarfile.TarFile, strip: int) -> list[tuple[tarfile.TarInfo, Path]]:
    out = []
    for m in tf.getmembers():
        pure = PurePosixPath(m.name)
        if pure.is_absolute() or ".." in pure.parts:
            raise DropError(f"unsafe path in archive: {m.name!r}")
        parts = [p for p in pure.parts if p != "."][strip:]
        if not parts or parts[0] == ".git":
            continue
        if m.isdir():
            out.append((m, Path(*parts)))
        elif m.isfile():
            out.append((m, Path(*parts)))
        else:
            raise DropError(f"refusing non-regular archive member (link/device): {m.name!r}")
    return out


def apply_tar(path: Path, dest: Path, strip: int, force: bool, dry_run: bool) -> str:
    with tarfile.open(path, "r:*") as tf, tempfile.TemporaryDirectory(prefix="apply_drop_") as tmpname:
        tmp = Path(tmpname)
        members = safe_members(tf, strip)
        if not any(m.isfile() for m, _ in members):
            raise DropError("archive contains no files")
        for m, rel in members:  # stage everything first: a bad archive never half-applies
            target = tmp / rel
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with tf.extractfile(m) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            os.chmod(target, (m.mode & 0o777) | 0o600)

        new, changed, same = [], [], []
        for m, rel in members:
            if not m.isfile():
                continue
            existing = dest / rel
            if not existing.exists():
                new.append(rel)
            elif existing.is_file() and existing.read_bytes() == (tmp / rel).read_bytes():
                same.append(rel)
            else:
                changed.append(rel)

        if changed and not force and is_git_repo(dest):
            dirty = dirty_paths(dest)
            clash = sorted(str(p) for p in changed if str(p) in dirty)
            if clash:
                raise DropError(
                    "would overwrite files with uncommitted local changes (commit/stash them, or use --force):\n  "
                    + "\n  ".join(clash)
                )

        if not dry_run:
            for rel in new + changed:
                (dest / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(tmp / rel, dest / rel)

    verb = "Would apply" if dry_run else "Applied"
    return f"{verb} archive: {len(new)} new, {len(changed)} modified, {len(same)} unchanged"


def dirty_paths(dest: Path) -> set[str]:
    """Paths (relative to dest) with uncommitted changes or untracked, per git status."""
    prefix = git(dest, "rev-parse", "--show-prefix").stdout.decode().strip()
    entries = git(dest, "status", "--porcelain", "-z", "--untracked-files=all").stdout.decode().split("\0")
    dirty, skip_next = set(), False
    for e in entries:
        if skip_next:  # rename/copy entries carry the original path as an extra field
            skip_next = False
            continue
        if len(e) < 4:
            continue
        if e[0] in "RC" or e[1] in "RC":
            skip_next = True
        p = e[3:]
        if p.startswith(prefix):
            dirty.add(p[len(prefix):])
    return dirty


# ---------- patch ----------

def apply_patch(path: Path, dest: Path, dry_run: bool) -> str:
    if not is_git_repo(dest):
        raise DropError(f"{dest} is not a git repository; patches are applied with `git apply`")
    git(dest, "apply", "--check", str(path.resolve()))  # all-or-nothing validation
    stat = git(dest, "apply", "--stat", str(path.resolve())).stdout.decode().strip().splitlines()
    summary = stat[-1].strip() if stat else "no changes"
    if not dry_run:
        git(dest, "apply", str(path.resolve()))
    return f"{'Would apply' if dry_run else 'Applied'} patch: {summary}"


# ---------- main ----------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Apply a downloaded tarball or git patch, then delete it.")
    ap.add_argument("file", nargs="?", help="tarball or patch (default: newest matching file in --downloads)")
    ap.add_argument("--dest", type=Path, help="target directory (default: git root of the current directory, else cwd)")
    ap.add_argument("--downloads", type=Path, default=Path.home() / "Downloads", help="where to look when no file is given")
    ap.add_argument("--glob", action="append", help="filename pattern for auto-discovery (repeatable)")
    ap.add_argument("--strip", type=int, default=0, help="strip N leading path components from archive members")
    ap.add_argument("--force", action="store_true", help="overwrite files even if they have uncommitted changes")
    ap.add_argument("--keep", action="store_true", help="do not delete the download after applying")
    ap.add_argument("-n", "--dry-run", action="store_true", help="check and report only; change nothing")
    ap.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation when auto-selecting a file")
    a = ap.parse_args(argv)

    try:
        dest = (a.dest or default_dest()).expanduser().resolve()
        if not dest.is_dir():
            raise DropError(f"destination {dest} is not a directory")

        if a.file:
            drop = Path(a.file).expanduser().resolve()
            if not drop.is_file():
                raise DropError(f"{drop} does not exist")
        else:
            try:
                drop = find_latest_drop(a.downloads.expanduser(), tuple(a.glob or DEFAULT_GLOBS))
            except DropError as e:
                print(f"Nothing to do: {e}", file=sys.stderr)
                return 2
            if not (a.yes or a.dry_run):
                if input(f"Apply {drop.name} to {dest}? [y/N] ").strip().lower() not in ("y", "yes"):
                    print("Cancelled.")
                    return 2

        kind = detect_kind(drop)
        print(f"{drop.name}: {kind} -> {dest}")
        msg = apply_tar(drop, dest, a.strip, a.force, a.dry_run) if kind == "tar" else apply_patch(drop, dest, a.dry_run)
        print(msg)

        if a.dry_run:
            print("Dry run: nothing changed, download kept.")
        elif a.keep:
            print(f"Kept {drop}")
        else:
            drop.unlink()
            print(f"Deleted {drop.name}")
        return 0
    except DropError as e:
        print(f"ERROR: {e}\nNothing was changed; the download was kept.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
