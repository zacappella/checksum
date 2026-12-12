"""Vendor names in your spending log, normalized like categories: likely duplicates ("Corner Cafe" and "Corner Caffe",
"Fresh Mart" and "FreshMart") are suggested for you to merge or keep separate; nothing is merged on its own."""
from __future__ import annotations

import difflib
import re
from collections import Counter

from .categories import label_key


def squash(name: str) -> str:
    """Letters and digits only: "Luigi's" and "Luigis", "Pet Haven" and "PetHaven" come out the same."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


def suggestions(counts: Counter, name, decided: set[str]) -> list[dict]:
    """counts: vendor spelling -> entries; name: your merges (vendor_namer); decided: vendor keys you've decided.
    Each vendor (spellings that normalize alike counted together, shown as its most-used spelling) that looks like a
    more-used one: written without spaces the same, one's words starting the other's, or a likely misspelling."""
    by_key: dict[str, Counter] = {}
    for spelling, n in counts.items():
        v = name(spelling)
        by_key.setdefault(label_key(v), Counter())[v] += n
    totals = {k: sum(c.values()) for k, c in by_key.items() if k}
    shown = {k: by_key[k].most_common(1)[0][0] for k in totals}
    names = sorted(totals, key=lambda k: (-totals[k], k))
    out = []
    for k in names:
        if k in decided:
            continue
        for other in names:
            if other == k or totals[other] < totals[k] or (totals[other] == totals[k] and other > k):
                continue
            a, b = k.split(), other.split()
            n = min(len(a), len(b))
            short = shown[k] if len(a) <= len(b) else shown[other]
            long_ = shown[other] if short == shown[k] else shown[k]
            if squash(shown[k]) == squash(shown[other]):
                why = "the same apart from punctuation or spaces"
            elif n and len(a) != len(b) and a[:n] == b[:n] and (n >= 2 or len(squash(short)) >= 6):
                # a one-word name only when it's distinctive: "Marla's" in "Marla's Deli", not "Bolt" in "Bolt Pay"
                why = f'"{long_}" starts with "{short}"'
            elif difflib.SequenceMatcher(None, squash(shown[k]), squash(shown[other])).ratio() >= 0.86:
                why = "looks like a misspelling"
            else:
                continue
            out.append(dict(vendor=shown[k], count=totals[k], target=shown[other], target_count=totals[other], why=why))
            break
    return out
