"""Where Checksum keeps its private data: outside the repo, in a directory only you can read."""
from __future__ import annotations

import os
import sys
from pathlib import Path


def data_dir() -> Path:
    env = os.environ.get("CHECKSUM_HOME")
    if env:
        return Path(env).expanduser()
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Checksum"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "checksum"


def ensure_private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def db_path() -> Path:
    return data_dir() / "checksum.db"


def config_path() -> Path:
    return data_dir() / "config.toml"
