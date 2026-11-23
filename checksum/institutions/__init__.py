"""Institution configs. Every module in this package that defines CONFIG (or CONFIGS, a list: for one PDF that
holds several documents, e.g. a credit card and a share statement) is registered automatically.
Drop a new file in here (e.g. one written by `python -m checksum suggest`) and it is picked up.
Files named local_*.py are git-ignored: use them for your real institutions' configs."""
import importlib
import pkgutil
import sys

ALL_CONFIGS = []
LOAD_ERRORS: list[str] = []

for _m in sorted(pkgutil.iter_modules(__path__), key=lambda m: m.name):
    try:
        _mod = importlib.import_module(f"{__name__}.{_m.name}")
        _cfgs = list(getattr(_mod, "CONFIGS", [])) + ([_mod.CONFIG] if getattr(_mod, "CONFIG", None) else [])
    except Exception as e:  # a broken draft file must not take the whole app down
        LOAD_ERRORS.append(f"{_m.name}: {type(e).__name__}: {e}")
        print(f"WARNING: could not load institution config {_m.name}: {e}", file=sys.stderr)
        continue
    ALL_CONFIGS.extend(_cfgs)
