"""Synthetic bank layout: sections with unsigned amounts, a daily-balance table to ignore."""
import re

from checksum.generic import Section, StatementConfig
from checksum.models import AccountKind

I = re.I
CONFIG = StatementConfig(
    institution="ACME Credit Union (checking)",
    kind=AccountKind.BANK,
    detect=re.compile(r"ACME CREDIT UNION", I),
    period=re.compile(r"Statement Period:\s*(?P<start>[\d/]+)\s*-\s*(?P<end>[\d/]+)", I),
    opening=re.compile(r"Beginning Balance\s+(?P<amt>\S+)", I),
    closing=re.compile(r"Ending Balance\s+(?P<amt>\S+)", I),
    sections=[
        Section(re.compile(r"DEPOSITS AND CREDITS", I), +1),
        Section(re.compile(r"WITHDRAWALS AND DEBITS", I), -1),
        Section(re.compile(r"DAILY BALANCE SUMMARY", I), None, active=False),
    ],
    skip=re.compile(r"^(Total |Page \d+ of \d+|ACME CREDIT UNION|Statement continued)", I),
)
