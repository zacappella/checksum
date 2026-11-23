"""Synthetic institution configs for the tests (and as worked examples to copy from). They are not in
checksum/institutions/, so the app only ever knows your real configs; importing the tests package registers them."""
from checksum.institutions import ALL_CONFIGS

from . import acme_checking, example_card, example_credit_union

EXAMPLE_CONFIGS = [acme_checking.CONFIG, example_card.CONFIG, *example_credit_union.CONFIGS]


def register() -> None:
    ALL_CONFIGS.extend(c for c in EXAMPLE_CONFIGS if c not in ALL_CONFIGS)
