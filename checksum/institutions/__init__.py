"""Institution configs. Every module in this package that defines CONFIG is registered automatically.
Drop a new file in here (e.g. one written by `python -m checksum suggest`) and it is picked up.
Files named local_*.py are git-ignored: use them for your real institutions' configs."""
import importlib
import pkgutil
import sys

ALL_CONFIGS = []
LOAD_ERRORS: list[str] = []

for _m in sorted(pkgutil.iter_modules(__path__), key=lambda m: m.name):
    try:
        _cfg = getattr(importlib.import_module(f"{__name__}.{_m.name}"), "CONFIG", None)
    except Exception as e:  # a broken draft file must not take the whole app down
        LOAD_ERRORS.append(f"{_m.name}: {type(e).__name__}: {e}")
        print(f"WARNING: could not load institution config {_m.name}: {e}", file=sys.stderr)
        continue
    if _cfg is not None:
        ALL_CONFIGS.append(_cfg)
