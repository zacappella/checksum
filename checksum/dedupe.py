"""Stable per-row hashes for re-import / overlapping-statement dedupe."""
import hashlib
import re
from collections import Counter

from .models import ParsedTransaction


def _norm(desc: str) -> str:
    return re.sub(r"\s+", " ", desc.upper()).strip()


def row_hashes(account_id: str, txns: list[ParsedTransaction]) -> list[str]:
    """Identical same-day charges (two $4.50 coffees) get an occurrence index so
    they stay distinct, yet hashes are stable across overlapping statements."""
    seen: Counter = Counter()
    out = []
    for t in txns:
        key = (t.posted.isoformat(), t.amount_cents, _norm(t.description))
        n = seen[key]
        seen[key] += 1
        out.append(hashlib.sha256(f"{account_id}|{key}|{n}".encode()).hexdigest())
    return out
