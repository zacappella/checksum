#!/usr/bin/env python3
"""Take the documentation screenshots from a DEMO data folder (see seed_demo.py).

    python scripts/seed_demo.py --home /tmp/checksum-demo --years 5
    python scripts/docs_screenshots.py --home /tmp/checksum-demo --out docs/assets/screenshots

Serves the demo data on a temporary 127.0.0.1 port (no access token: it's fictional data and the server only lives
for the duration of the script) and photographs each page with headless Chrome or Chromium (found on macOS or Linux; set CHECKSUM_CHROME to use another)
using a throwaway profile, so your own browser profile is never touched.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import os
import shutil

CHROME_CANDIDATES = ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",  # macOS
                     "/Applications/Chromium.app/Contents/MacOS/Chromium",
                     "google-chrome", "google-chrome-stable", "chromium", "chromium-browser")  # Linux (PATH)


def find_chrome() -> str:
    """CHECKSUM_CHROME if set, else Google Chrome or Chromium wherever this OS puts it."""
    if os.environ.get("CHECKSUM_CHROME"):
        return os.environ["CHECKSUM_CHROME"]
    for c in CHROME_CANDIDATES:
        path = c if os.path.isabs(c) else shutil.which(c)
        if path and os.path.exists(path):
            return path
    raise SystemExit("Chrome or Chromium not found: install one, or set CHECKSUM_CHROME to its path.")

# (file name, path, window height). Each page is taken twice: <name>.png (light) and <name>-dark.png (dark); the docs
# show the one matching the reader's theme (Zensical's #only-light / #only-dark image suffixes).
PAGES = [
    ("overview", "/", 1500),
    ("cashflow", "/cashflow?month=2026-10&open=Groceries", 4100),
    ("cashflow-year", "/cashflow?view=year&open=Car", 6170),
    ("cashflow-range", "/cashflow?view=range&span=60", 4520),
    ("trends", "/trends", 3600),
    ("insights", "/insights", 2100),
    ("categories", "/categories", 2300),
    ("reconcile", "/reconcile?month=2026-10", 1700),
    ("reconcile-in-progress", "/reconcile?month=2026-11", 1350),
    ("transactions", "/review?month=2026-10", 1600),
    ("spending-log", "/log?month=2026-11", 2650),
    ("google-sheets", "/sheet", 1150),
    ("issues", "/sheet/issues", 1500),
    ("accounts", "/accounts", 1250),
    ("import", "/import-folder", 1500),
    # The README's: just the top of a page, so they stay readable at GitHub's width.
    ("readme-cashflow", "/cashflow?view=year", 1010),
    ("readme-trends", "/trends", 1010),
    ("readme-insights", "/insights", 1010),
]
SCHEMES = (("light", ""), ("dark", "-dark"))


def serve(home: Path):
    from werkzeug.serving import make_server

    from checksum.config import load_reconcile_rules, load_sheet_config
    from checksum.web import create_app

    cfg = home / "config.toml"
    app = create_app(None, db_path=home / "checksum.db", config_loader=lambda: load_sheet_config(cfg),
                     rules_loader=lambda: load_reconcile_rules(cfg), folder_default=lambda: home / "statements",
                     secret_key=b"demo-only-" * 4)
    server = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


CHROME_PATH = ""


def shoot(url: str, out: Path, height: int, scheme: str, profile: str) -> None:
    args = [CHROME_PATH, "--headless=new", "--hide-scrollbars", "--no-first-run", "--no-default-browser-check",
            "--disable-extensions", f"--user-data-dir={profile}", f"--window-size=1280,{height}",
            "--virtual-time-budget=3000", f"--blink-settings=preferredColorScheme={0 if scheme == 'dark' else 1}",
            f"--screenshot={Path(out).resolve()}", url]
    subprocess.run(args, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)


def recurring_box(trends: Path) -> tuple[int, int, int, int]:
    """Where the "Recurring charges" section is in the light Trends screenshot (headless Chrome doesn't scroll to
    #anchors); the same box is cut from both the light and dark screenshots, whose layouts are identical. The recurring cards are the only place where both halves of the page are white card with background
    showing down the middle (two cards per row); the section's heading sits just above the first such row."""
    from PIL import Image

    img = Image.open(trends).convert("RGB")
    w, h = img.size
    bg = img.getpixel((5, h - 5))
    white = lambda x, y: all(c >= 250 for c in img.getpixel((x, y)))
    run, first_card = 0, None
    for y in range(h):
        gap = not any(white(w // 2 + dx, y) for dx in (-2, 0, 2))  # background (tinted by card shadows) in the middle
        run = run + 1 if white(w // 2 - 10, y) and white(w // 2 + 10, y) and gap else 0  # card padding beside the gap
        if run == 60:
            first_card = y - 60
            break
    end = max(y for y in range(h) if any(img.getpixel((xx, y)) != bg for xx in range(150, w - 150, 40))) + 24
    top = max(0, first_card - 120) if first_card else 0
    return (120, top, w - 120, min(end, h))


def crop(src: Path, box: tuple[int, int, int, int], out: Path) -> None:
    from PIL import Image

    Image.open(src).crop(box).save(out, optimize=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--home", required=True, type=Path, help="a demo data folder made by seed_demo.py")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--only", nargs="*", help="just these screenshots (file names without .png)")
    a = ap.parse_args()
    home = a.home.expanduser().resolve()
    if not (home / "spending-log").is_dir():
        print(f"{home} doesn't look like a demo folder (run seed_demo.py first).", file=sys.stderr)
        return 2
    a.out.mkdir(parents=True, exist_ok=True)
    server = serve(home)
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        global CHROME_PATH
        CHROME_PATH = find_chrome()
        # Ubuntu's Chromium is a snap, which can't see /tmp: keep its throwaway profile under the home folder there.
        tmp_root = Path.home() / ".cache" if "/snap/" in os.path.realpath(CHROME_PATH) else None
        if tmp_root:
            tmp_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="checksum-shots-", dir=tmp_root) as profile:
            for name, path, height in PAGES:
                if a.only and name not in a.only:
                    continue
                for scheme, suffix in SCHEMES:
                    out = a.out / f"{name}{suffix}.png"
                    shoot(base + path, out, height, scheme, profile)
                    print(f"{out} ({out.stat().st_size // 1024} KB)")
                if name == "trends":
                    box = recurring_box(a.out / "trends.png")
                    for _, suffix in SCHEMES:
                        crop(a.out / f"trends{suffix}.png", box, a.out / f"recurring{suffix}.png")
                        print(f"{a.out / f'recurring{suffix}.png'} (cropped from Trends)")
    finally:
        server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
