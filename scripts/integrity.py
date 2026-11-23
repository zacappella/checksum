#!/usr/bin/env python3
"""integrity: detect drift between two copies of the project (your repo vs. Claude's sandbox).

Each side fingerprints its files with this same script. Equal digests = identical content.

    python3 scripts/integrity.py manifest              # compact, paste-able manifest of this repo
    python3 scripts/integrity.py manifest | pbcopy     # ...straight to the clipboard (macOS)
    python3 scripts/integrity.py verify 3f2a9c1b7d4e   # does this tree match the digest Claude gave me?
    python3 scripts/integrity.py compare mine.txt .    # which files differ? (dir, tarball, manifest file, or - for stdin)

What is fingerprinted (so both sides agree):
  * git repo (root): TRACKED files as they are in the working tree, so uncommitted edits show up as drift.
    `git add -A` new files first, or pass --untracked. --head fingerprints the committed state instead.
  * tarball: every file in it.   * plain directory: all files except .git, __pycache__, venvs, *.pyc, .DS_Store.
Each file is hashed as raw bytes (SHA-256, first 12 hex chars) with its executable bit. The digest covers all
lines, and a pasted manifest re-verifies its own digest, so a truncated/edited paste is detected.
Not adversarial-safe: this detects accidental drift, not tampering. Standard library only.
Exit codes: 0 match, 1 drift, 2 error.
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

SHORT = 12
EXCLUDE_DIRS = {".git", "__pycache__", ".venv", "venv", "node_modules", ".pytest_cache", ".mypy_cache"}
EXCLUDE_FILES = (".DS_Store", "*.pyc")
LINE_RE = re.compile(r"^([0-9a-f]{12}) ([xl-]) (.+)$")


class IntegrityError(Exception):
    pass


def h(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:SHORT]


class Manifest:
    """files: path -> (sha12, mode) with mode in 'x' (executable), 'l' (symlink), '-' (regular)."""

    def __init__(self, files: dict[str, tuple[str, str]], meta: dict[str, str] | None = None):
        self.files = files
        self.meta = meta or {}

    def lines(self) -> list[str]:
        return [f"{sha} {mode} {path}" for path, (sha, mode) in sorted(self.files.items())]

    @property
    def digest(self) -> str:
        return hashlib.sha256(("\n".join(self.lines()) + "\n").encode("utf-8", "surrogateescape")).hexdigest()[:SHORT]

    def to_text(self) -> str:
        head = ["# integrity v1"] + [f"# {k}: {v}" for k, v in self.meta.items()]
        head += [f"# files: {len(self.files)}", f"# digest: {self.digest}"]
        return "\n".join(head + self.lines()) + "\n"

    @classmethod
    def from_text(cls, text: str) -> "Manifest":
        files, meta = {}, {}
        for raw in text.splitlines():
            line = raw.rstrip()
            if not line:
                continue
            if line.startswith("#"):
                m = re.match(r"^#\s+([\w-]+):\s*(.*)$", line)
                if m:
                    meta[m.group(1)] = m.group(2)
                continue
            m = LINE_RE.match(line)
            if not m:
                raise IntegrityError(f"unrecognized manifest line: {line[:80]!r}")
            files[m.group(3)] = (m.group(1), m.group(2))
        if not files:
            raise IntegrityError("manifest contains no files")
        mf = cls(files, {k: v for k, v in meta.items() if k not in ("files", "digest")})
        if "digest" in meta and meta["digest"] != mf.digest:
            raise IntegrityError(
                f"manifest digest mismatch (header says {meta['digest']}, contents hash to {mf.digest}): "
                "the paste was probably truncated or edited"
            )
        return mf


# ---------- sources ----------

def _git(root: Path, *args: str, check: bool = True) -> bytes:
    try:
        r = subprocess.run(["git", "-C", str(root), *args], capture_output=True)
    except FileNotFoundError:
        raise IntegrityError("git is not installed or not on PATH")
    if check and r.returncode != 0:
        raise IntegrityError(f"git {' '.join(args)} failed: {r.stderr.decode(errors='replace').strip()}")
    return r.stdout if r.returncode == 0 else b""


def is_git_root(root: Path) -> bool:
    try:
        top = _git(root, "rev-parse", "--show-toplevel", check=False).decode().strip()
    except IntegrityError:
        return False
    return bool(top) and Path(top).resolve() == root.resolve()


def _excluded(parts: tuple[str, ...]) -> bool:
    return any(p in EXCLUDE_DIRS or p.endswith(".egg-info") for p in parts[:-1]) or any(
        fnmatch.fnmatch(parts[-1], pat) for pat in EXCLUDE_FILES
    )


def from_tar(path: Path, meta: dict[str, str] | None = None) -> Manifest:
    files = {}
    with tarfile.open(path, "r:*") as tf:
        for m in tf.getmembers():
            name = m.name.removeprefix("./")
            parts = Path(name).parts
            if not name or name == "." or not parts or parts[0] == ".git":
                continue
            if m.isfile():
                files[name] = (h(tf.extractfile(m).read()), "x" if m.mode & 0o111 else "-")
            elif m.issym():
                files[name] = (h(m.linkname.encode()), "l")
    return Manifest(files, {"source": "archive", **(meta or {})})


def _git_meta(root: Path) -> dict[str, str]:
    tracked_changes, untracked, skip = 0, 0, False
    for e in _git(root, "status", "--porcelain", "-z", "--untracked-files=all").decode(errors="replace").split("\0"):
        if skip:
            skip = False
            continue
        if len(e) < 4:
            continue
        if e[0] in "RC" or e[1] in "RC":
            skip = True
        if e.startswith("??"):
            untracked += 1
        else:
            tracked_changes += 1
    meta = {"repo": root.resolve().name}
    if _git(root, "rev-parse", "--verify", "HEAD", check=False):
        meta["commit"] = _git(root, "rev-parse", "--short=7", "HEAD").decode().strip()
    state = "clean" if not (tracked_changes or untracked) else (
        f"dirty ({tracked_changes} modified, {untracked} untracked)")
    meta["state"] = state
    if state == "clean" and "commit" in meta:
        meta["tree"] = _git(root, "rev-parse", "--short=12", "HEAD^{tree}").decode().strip()
    return meta


def from_head(root: Path) -> Manifest:
    with tempfile.TemporaryDirectory(prefix="integrity_") as tmp:
        tar = Path(tmp) / "head.tar"
        _git(root, "archive", "--format=tar", "-o", str(tar), "HEAD")
        meta = _git_meta(root)
        meta.pop("state", None)
        meta.pop("tree", None)
        meta["tree"] = _git(root, "rev-parse", "--short=12", "HEAD^{tree}").decode().strip()
        mf = from_tar(tar, meta)
    mf.meta["source"] = "HEAD (committed state)"
    return mf


def _hash_path(p: Path) -> tuple[str, str] | None:
    if p.is_symlink():
        return h(str(p.readlink()).encode()), "l"
    if p.is_file():
        return h(p.read_bytes()), "x" if p.stat().st_mode & 0o111 else "-"
    return None  # deleted, or a directory/submodule


def from_dir(root: Path, untracked: bool = False) -> Manifest:
    files: dict[str, tuple[str, str]] = {}
    if is_git_root(root):
        names = set(_git(root, "ls-files", "-z", "--cached").decode("utf-8", "surrogateescape").split("\0"))
        if untracked:
            names |= set(_git(root, "ls-files", "-z", "--others", "--exclude-standard")
                         .decode("utf-8", "surrogateescape").split("\0"))
        for n in sorted(x for x in names if x):
            hp = _hash_path(root / n)
            if hp:
                files[n] = hp
        meta = {**_git_meta(root), "source": "working tree, " + ("tracked + untracked files" if untracked else "tracked files")}
    else:
        for p in sorted(root.rglob("*")):
            rel = p.relative_to(root)
            if _excluded(rel.parts):
                continue
            hp = _hash_path(p)
            if hp:
                files[rel.as_posix()] = hp
        meta = {"repo": root.resolve().name, "source": "directory (all files except caches/venvs)"}
    return Manifest(files, meta)


def load_any(spec: str, head: bool = False, untracked: bool = False) -> Manifest:
    if spec == "-":
        return Manifest.from_text(sys.stdin.read())
    p = Path(spec).expanduser()
    if p.is_dir():
        if head:
            if not is_git_root(p):
                raise IntegrityError(f"--head needs the root of a git repository, not {p}")
            return from_head(p)
        return from_dir(p, untracked)
    if p.is_file():
        return from_tar(p) if tarfile.is_tarfile(p) else Manifest.from_text(p.read_text(errors="replace"))
    raise IntegrityError(f"{spec}: not a directory, tarball, or manifest file")


# ---------- comparing ----------

def diff(a: Manifest, b: Manifest) -> dict[str, list[str]]:
    fa, fb = a.files, b.files
    return {
        "only_a": sorted(set(fa) - set(fb)),
        "only_b": sorted(set(fb) - set(fa)),
        "differs": sorted(p for p in set(fa) & set(fb) if fa[p][0] != fb[p][0]),
        "mode": sorted(p for p in set(fa) & set(fb) if fa[p][0] == fb[p][0] and fa[p][1] != fb[p][1]),
    }


def describe(label: str, m: Manifest) -> str:
    bits = [f"{len(m.files)} files", f"digest {m.digest}"]
    bits += [f"{k} {m.meta[k]}" for k in ("commit", "state") if k in m.meta]
    return f"{label}: " + ", ".join(bits)


def cmd_compare(a_spec: str, b_spec: str, head: bool, untracked: bool) -> int:
    a, b = load_any(a_spec, head, untracked), load_any(b_spec, head, untracked)
    print(describe(f"A ({a_spec})", a))
    print(describe(f"B ({b_spec})", b))
    d = diff(a, b)
    total = sum(map(len, d.values()))
    if not total:
        print("NO DRIFT: contents are identical.")
        return 0
    print(f"DRIFT: {total} difference(s)")
    for key, title in (("differs", "content differs"), ("only_a", "only in A"),
                       ("only_b", "only in B"), ("mode", "executable bit differs")):
        for p in d[key]:
            print(f"  {title:<22} {p}")
    print("Hint: 'content differs' usually means a patch not applied (or applied twice), or local edits; "
          "'only in A/B' means a file was added/removed on one side. Compare with `git diff` locally.")
    return 1


def cmd_verify(expected: str, path: str, head: bool, untracked: bool) -> int:
    exp = expected.strip().lower()
    if not re.fullmatch(r"[0-9a-f]{8,12}", exp):
        raise IntegrityError("digest must be 8-12 hex characters")
    m = load_any(path, head, untracked)
    if m.digest.startswith(exp):
        print(f"OK: matches digest {m.digest} ({len(m.files)} files).")
        return 0
    print(f"DRIFT: expected digest {exp}, this tree is {m.digest} ({len(m.files)} files).")
    if m.meta.get("state", "clean") != "clean":
        print(f"  Working tree is {m.meta['state']}. If new files are untracked, run `git add -A` and retry.")
    print("  Run `python3 scripts/integrity.py manifest` and paste it to Claude to see exactly which files differ.")
    return 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Detect drift between your repo and Claude's copy.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--head", action="store_true", help="fingerprint the committed state (HEAD), not the working tree")
        p.add_argument("--untracked", action="store_true", help="also include untracked, non-ignored files")

    pm = sub.add_parser("manifest", help="print a compact, paste-able manifest")
    pm.add_argument("path", nargs="?", default=".", help="repo/directory/tarball (default: .)")
    pm.add_argument("-o", "--output", type=Path, help="write to a file instead of stdout")
    common(pm)
    pv = sub.add_parser("verify", help="check a tree against an expected digest")
    pv.add_argument("digest")
    pv.add_argument("path", nargs="?", default=".")
    common(pv)
    pc = sub.add_parser("compare", help="list files that differ between two sources")
    pc.add_argument("a", help="repo/dir, tarball, manifest file, or - for stdin")
    pc.add_argument("b", nargs="?", default=".", help="default: the current directory")
    common(pc)
    a = ap.parse_args(argv)

    try:
        if a.cmd == "manifest":
            text = load_any(a.path, a.head, a.untracked).to_text()
            if a.output:
                a.output.write_text(text)
                print(f"Wrote {a.output}", file=sys.stderr)
            else:
                print(text, end="")
            return 0
        if a.cmd == "verify":
            return cmd_verify(a.digest, a.path, a.head, a.untracked)
        return cmd_compare(a.a, a.b, a.head, a.untracked)
    except IntegrityError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
