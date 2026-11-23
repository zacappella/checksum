"""Synthetic credit-union layout: one PDF holding two documents. The card statement comes first (prints only its
closing date and cycle length); the share statement lists each account under a "NAME ID 0004" header with its own
Beginning/Ending Balance, signed amounts and a running balance. Shows CONFIGS, `pages` and `segment`."""
import re

from checksum.generic import Section, StatementConfig
from checksum.models import AccountKind

M = r"-?\$?(?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2}"
DETECT = re.compile(r"EXAMPLE FCU")

SHARES = StatementConfig(
    institution="Example FCU",
    kind=AccountKind.BANK,
    detect=DETECT,
    pages=re.compile(r"Page Number: Regular \d+ of \d+$", re.M),
    period=re.compile(r"Statement Period: (?P<start>\d\d/\d\d/\d\d) to (?P<end>\d\d/\d\d/\d\d)"),
    segment=re.compile(r"^(?P<name>[A-Z][A-Z0-9 &/\-]*?) ID (?P<key>\d{4})$"),
    opening=re.compile(rf"Beginning Balance (?P<amt>{M})"),
    closing=re.compile(rf"Ending Balance (?P<amt>{M})"),
    amount_index=-2,
    skip=re.compile("^(?:" + "|".join([
        r"\d\d/\d\d (?:Beginning|Ending) Balance ", r"Member Number:", r"Statement Period:", r"Page Number:",
        r"~~~PAGE", r"Annual Percentage Yield Earned:",
    ]) + ")"),
)

CARD = StatementConfig(
    institution="Example FCU Visa",
    kind=AccountKind.CARD,
    detect=DETECT,
    pages=re.compile(r"\bVISA Page \d+$", re.M),
    period=re.compile(r"Statement Closing Date (?P<end>\d\d/\d\d/\d\d)[\s\S]*?Days in Billing Cycle (?P<days>\d+)"),
    opening=re.compile(rf"^Previous Balance (?P<amt>{M})", re.M),
    closing=re.compile(rf"^New Balance (?P<amt>{M})", re.M),
    sections=[
        Section(re.compile(r"Date Date Reference Description"), None),
        Section(re.compile(r"INTEREST CHARGE CALCULATION$"), None, active=False),
    ],
    invert_printed=True,
)

CONFIGS = [CARD, SHARES]
