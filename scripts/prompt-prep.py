#!/usr/bin/env python3
"""prompt-prep: package a safe snapshot of this repo plus a ready-to-paste prompt for a new Claude session.

    python3 scripts/prompt-prep.py                    # snapshot HEAD into ~/Downloads, print the prompt
    python3 scripts/prompt-prep.py --task "Build the CSV/QFX importer"
    python3 scripts/prompt-prep.py --wip              # also include a diff of uncommitted tracked changes
    python3 scripts/prompt-prep.py -n                 # run all checks, create nothing
    # options: --repo DIR --out DIR --copy --prune --allow-dirty --allow-sensitive

What it does, in order:
  1. Requires a git repo with at least one commit; refuses a dirty tree unless --wip/--allow-dirty.
  2. Builds the snapshot with `git archive HEAD`: only tracked files, so git-ignored statements,
     databases, and keys can never be included.
  3. Scans the finished archive (names AND contents) for things that must not be uploaded:
     financial/data file types, credential files, private keys, API tokens, and Luhn-valid card
     numbers. Findings never print the secret itself. Refuses unless --allow-sensitive.
  4. Names it snap-<repo>-<sha>.tar.gz (deliberately NOT matching apply_drop.py's checksum* glob,
     so a stale snapshot can never be auto-applied over newer work).
Standard library only. Exit codes: 0 ok, 1 refused/failed.
"""
from __future__ import annotations

import argparse
import importlib.util
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path

MAX_SCAN_BYTES = 1_000_000
WARN_SIZE_BYTES = 25 * 1024 * 1024

SENSITIVE_NAME = re.compile(
    r"(\.(pdf|csv|qfx|ofx|db|sqlite3?|pem|key|p12|pfx)$)"
    r"|(^|/)\.env(\..*)?$"
    r"|(^|/)(credentials|token)\.json$"
    r"|service[-_]?account.*\.json$",
    re.I,
)
SECRET_PATTERNS = [
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("Google service-account key", re.compile(r'"type"\s*:\s*"service_account"')),
    ("AWS access key id", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("Anthropic API key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("Slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}")),
]
CARD_CANDIDATE = re.compile(r"\b(?:\d{13,19}|\d{4}[ -]\d{4}[ -]\d{4}[ -]\d{1,7}|\d{4}[ -]\d{6}[ -]\d{5})\b")


class PrepError(Exception):
    """A reason to stop; nothing is left behind."""


@dataclass(frozen=True)
class Finding:
    path: str
    line: int  # 0 = filename-level
    label: str


# ---------- git ----------

def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    try:
        r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True)
    except FileNotFoundError:
        raise PrepError("git is not installed or not on PATH")
    if check and r.returncode != 0:
        raise PrepError(f"git {' '.join(args)} failed: {r.stderr.decode(errors='replace').strip()}")
    return r


def find_repo(arg: Path | None) -> Path:
    start = (arg or Path.cwd()).expanduser().resolve()
    r = git(start, "rev-parse", "--show-toplevel", check=False)
    if r.returncode != 0:
        raise PrepError(f"{start} is not inside a git repository")
    return Path(r.stdout.decode().strip())


def head_info(repo: Path) -> dict:
    if git(repo, "rev-parse", "--verify", "HEAD", check=False).returncode != 0:
        raise PrepError("repository has no commits yet; make the initial commit first")
    out = lambda *a: git(repo, *a).stdout.decode().strip()
    return {
        "sha": out("rev-parse", "--short=7", "HEAD"),
        "branch": out("rev-parse", "--abbrev-ref", "HEAD"),
        "subject": out("log", "-1", "--format=%s"),
        "recent": out("log", "-3", "--format=%h %s").splitlines(),
    }


def dirty_state(repo: Path) -> tuple[list[str], list[str]]:
    """(tracked files with uncommitted changes, untracked non-ignored files)"""
    tracked, untracked, skip = [], [], False
    for e in git(repo, "status", "--porcelain", "-z", "--untracked-files=all").stdout.decode().split("\0"):
        if skip:
            skip = False
            continue
        if len(e) < 4:
            continue
        if e[0] in "RC" or e[1] in "RC":
            skip = True
        (untracked if e.startswith("??") else tracked).append(e[3:])
    return tracked, untracked


# ---------- scanning ----------

def luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


def scan_bytes(path: str, data: bytes) -> list[Finding]:
    if len(data) > MAX_SCAN_BYTES or b"\0" in data[:8192]:
        return []
    found = []
    for n, line in enumerate(data.decode("utf-8", errors="replace").splitlines(), 1):
        for label, rx in SECRET_PATTERNS:
            if rx.search(line):
                found.append(Finding(path, n, label))
        for m in CARD_CANDIDATE.finditer(line):
            digits = re.sub(r"\D", "", m.group())
            if 13 <= len(digits) <= 19 and luhn_ok(digits):
                found.append(Finding(path, n, "possible payment card number"))
    return found


def scan_archive(archive: Path) -> list[Finding]:
    found = []
    with tarfile.open(archive, "r:*") as tf:
        for m in tf.getmembers():
            if not m.isfile():
                continue
            name = m.name.removeprefix("./")
            if SENSITIVE_NAME.search(name):
                found.append(Finding(name, 0, "sensitive file type/name"))
                continue
            found += scan_bytes(name, tf.extractfile(m).read())
    return found


def format_findings(findings: list[Finding], limit: int = 20) -> str:
    lines = [f"  {f.path}" + (f":{f.line}" if f.line else "") + f"  ({f.label})" for f in findings[:limit]]
    if len(findings) > limit:
        lines.append(f"  ... and {len(findings) - limit} more")
    return "\n".join(lines)


# ---------- prompt ----------

def next_tasks(repo: Path) -> list[str]:
    p = repo / "ROADMAP.md"
    if not p.exists():
        return []
    tasks, in_next = [], False
    for line in p.read_text(errors="replace").splitlines():
        if line.startswith("#"):
            in_next = "next up" in line.lower()
        elif in_next and line.lstrip().startswith("- [ ]"):
            tasks.append(line.split("]", 1)[1].strip())
    return tasks


def load_integrity():
    """scripts/integrity.py as a module, or None if this checkout doesn't have it yet."""
    p = Path(__file__).resolve().with_name("integrity.py")
    if not p.exists():
        return None
    spec = importlib.util.spec_from_file_location("integrity", p)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["integrity"] = mod
    spec.loader.exec_module(mod)
    return mod


def build_prompt(repo: Path, info: dict, task: str | None, wip_name: str | None, has_roadmap: bool,
                 digest: str | None = None) -> str:
    if task:
        task_line = task
    else:
        open_tasks = [t for t in next_tasks(repo) if "blocked" not in t.lower()]
        task_line = (
            f"{open_tasks[0]} (first unblocked item under 'Next up' in ROADMAP.md; tell me if you'd choose differently)"
            if open_tasks else "Read ROADMAP.md and propose the best next step."
        )
    read_what = "ROADMAP.md and README.md" if has_roadmap else "README.md"
    if digest:
        first = (f"Extract the attached snapshot and, from its root, run `python3 scripts/integrity.py verify {digest} .`. "
                 f"It must print OK; if it doesn't, stop and tell me. Then read {read_what}.")
    else:
        first = f"Extract the attached snapshot and read {read_what} first."
    steps = [first, f"Task: {task_line}"]
    if wip_name:
        steps.append(f"I also attached {wip_name}: uncommitted changes on top of that commit. Apply it first.")
    steps += [
        "Build and test inside the snapshot, using synthetic data only (I will never upload real statements).",
        f"Deliver your changes as a git patch against {info['sha']} (`git diff` format, which I apply with "
        "scripts/apply_drop.py), including updates to ROADMAP.md.",
        "If you need real statement layouts, tell me what to run locally and what to redact.",
    ]
    if digest:
        steps.append("When done, `git add -A` in your final tree, run `python3 scripts/integrity.py manifest`, and tell me its "
                     "digest, so I can confirm with `python3 scripts/integrity.py verify <digest>` after applying your patch.")
    body = "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1))
    recent = "\n".join(f"  {r}" for r in info["recent"])
    where = f" on {info['branch']}" if info["branch"] != "HEAD" else ""  # "HEAD" means detached
    return (
        f"Continue my {repo.name} project. Attached is a snapshot of my repo at commit {info['sha']}"
        f"{where}: \"{info['subject']}\".\n\n{body}\n\nRecent commits:\n{recent}\n"
    )


def copy_to_clipboard(text: str) -> bool:
    for cmd in (["pbcopy"], ["wl-copy"], ["xclip", "-selection", "clipboard"], ["clip"]):
        if shutil.which(cmd[0]):
            subprocess.run(cmd, input=text.encode(), check=False)
            return True
    return False


# ---------- main ----------

def human(n: int) -> str:
    return f"{n / 1024:.0f} KB" if n < 1024 * 1024 else f"{n / 1024 / 1024:.1f} MB"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Make a safe repo snapshot and a ready-to-paste Claude prompt.")
    ap.add_argument("--repo", type=Path, help="repo directory (default: the git repo containing the cwd)")
    ap.add_argument("--out", type=Path, help="where to write files (default: ~/Downloads, else cwd)")
    ap.add_argument("--task", help="what you want done this session (default: first unblocked ROADMAP item)")
    ap.add_argument("--wip", action="store_true", help="also write a diff of uncommitted TRACKED changes")
    ap.add_argument("--allow-dirty", action="store_true", help="snapshot HEAD even if the working tree is dirty")
    ap.add_argument("--allow-sensitive", action="store_true", help="proceed despite scan findings (be sure!)")
    ap.add_argument("--prune", action="store_true", help="delete older snapshots of this repo in --out")
    ap.add_argument("--copy", action="store_true", help="copy the prompt to the clipboard")
    ap.add_argument("-n", "--dry-run", action="store_true", help="run all checks, create nothing")
    a = ap.parse_args(argv)

    try:
        repo = find_repo(a.repo)
        info = head_info(repo)
        out = (a.out or (Path.home() / "Downloads" if (Path.home() / "Downloads").is_dir() else Path.cwd())).expanduser()
        if not out.is_dir():
            raise PrepError(f"output directory {out} does not exist")

        tracked, untracked = dirty_state(repo)
        if (tracked or untracked) and not (a.wip or a.allow_dirty):
            shown = [f"M {p}" for p in tracked[:10]] + [f"? {p}" for p in untracked[:10]]
            raise PrepError(
                "working tree has uncommitted changes, which a snapshot of HEAD would not contain:\n  "
                + "\n  ".join(shown)
                + "\nCommit them, or use --wip (include tracked changes as a diff) / --allow-dirty (ignore them)."
            )
        if untracked and a.wip:
            print(f"NOTE: {len(untracked)} untracked file(s) are NOT included (git add them to include): "
                  + ", ".join(untracked[:5]) + (" ..." if len(untracked) > 5 else ""))

        snap = out / f"snap-{repo.name}-{info['sha']}.tar.gz"
        wip = out / f"snap-{repo.name}-{info['sha']}.wip.diff"
        with tempfile.TemporaryDirectory(prefix="prompt_prep_") as tmp:
            staged = Path(tmp) / snap.name
            git(repo, "archive", "--format=tar.gz", "-o", str(staged), "HEAD")
            findings = scan_archive(staged)
            diff = b""
            if a.wip and tracked:
                diff = git(repo, "diff", "HEAD", "--binary").stdout
                findings += scan_bytes("(wip diff)", diff)
            if findings and not a.allow_sensitive:
                raise PrepError(
                    f"{len(findings)} finding(s): do NOT upload this until resolved "
                    "(remove from git history/contents, or pass --allow-sensitive if they are false positives):\n"
                    + format_findings(findings)
                )
            with tarfile.open(staged, "r:*") as tf:
                names = {m.name.removeprefix("./") for m in tf.getmembers() if m.isfile()}
                nfiles = len(names)
            has_roadmap = "ROADMAP.md" in names
            size = staged.stat().st_size
            digest = None
            if "scripts/integrity.py" in names and (integ := load_integrity()):
                digest = integ.from_tar(staged).digest
            if not a.dry_run:
                shutil.move(str(staged), snap)
                if diff:
                    wip.write_bytes(diff)

        prompt = build_prompt(repo, info, a.task, wip.name if (a.wip and tracked) else None, has_roadmap, digest)

        verb = "Would create" if a.dry_run else "Created"
        print(f"{verb}: {snap}  ({nfiles} files, {human(size)})")
        if a.wip and tracked:
            print(f"{verb}: {wip}  ({len(tracked)} changed tracked file(s))")
        if digest:
            print(f"Snapshot integrity digest: {digest}")
        print(f"Checks passed: tracked files only, no sensitive names/keys/tokens/card numbers"
              + (f" ({len(findings)} finding(s) overridden)" if findings else ""))
        if not has_roadmap:
            print("WARNING: no ROADMAP.md in the snapshot; Claude will lack project context.")
        if size > WARN_SIZE_BYTES:
            print(f"WARNING: snapshot is {human(size)}; it may be too large to upload.")

        if a.prune and not a.dry_run:
            keep = {snap.name, wip.name}
            for old in [*out.glob(f"snap-{repo.name}-*.tar.gz"), *out.glob(f"snap-{repo.name}-*.wip.diff")]:
                if old.name not in keep:
                    old.unlink()
                    print(f"Pruned {old.name}")

        print("\n----- paste this prompt with the attachment(s) -----")
        print(prompt, end="")
        print("-----------------------------------------------------")
        if a.copy:
            print("Prompt copied to clipboard." if copy_to_clipboard(prompt) else "No clipboard tool found; copy it manually.")
        if not a.dry_run:
            print("Tip: delete the snapshot after uploading (or use --prune next time).")
        return 0
    except PrepError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
