#!/usr/bin/env python3
"""Build the documentation into a temporary folder to check it, without touching site/.

    python scripts/docs_check.py

`zensical serve` serves (and rebuilds into) site/, so building or deleting site/ while it runs breaks the preview.
This writes a copy of zensical.toml whose site_dir is a hidden .docs-check/ folder, builds it in strict mode, reports,
and removes both (they're git-ignored in case it's interrupted). Exit code 0 when the build succeeds.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


CHECK_CONFIG = ROOT / ".zensical-check.toml"  # zensical wants a docs_dir relative to the config file
CHECK_SITE = ".docs-check"  # both git-ignored and removed afterwards


def main() -> int:
    config = (ROOT / "zensical.toml").read_text(encoding="utf-8")
    config, n = re.subn(r'(?m)^site_dir\s*=\s*".*"$', f'site_dir = "{CHECK_SITE}"', config)
    if n != 1:
        print("zensical.toml must set site_dir on one line under [project]", file=sys.stderr)
        return 2
    out = ROOT / CHECK_SITE
    try:
        CHECK_CONFIG.write_text(config, encoding="utf-8")
        zensical = shutil.which("zensical") or str(Path(sys.executable).with_name("zensical"))
        result = subprocess.run([zensical, "build", "--strict", "-f", str(CHECK_CONFIG)], cwd=ROOT)
        pages = len(list(out.rglob("*.html"))) if out.exists() else 0
    finally:
        CHECK_CONFIG.unlink(missing_ok=True)
        shutil.rmtree(out, ignore_errors=True)
    ok = result.returncode == 0 and pages > 0
    print(f"{'OK' if ok else 'FAILED'}: {pages} HTML pages built in a temporary folder (site/ untouched)")
    return 0 if ok else (result.returncode or 1)


if __name__ == "__main__":
    sys.exit(main())
