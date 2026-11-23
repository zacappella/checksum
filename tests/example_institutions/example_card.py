"""Synthetic credit-card layout: no year on dates, period spans Dec->Jan, payments printed negative."""
import re

from checksum.generic import Section, StatementConfig
from checksum.models import AccountKind

I = re.I
CONFIG = StatementConfig(
    institution="Example Visa (card)",
    kind=AccountKind.CARD,
    detect=re.compile(r"EXAMPLE VISA CARD", I),
    period=re.compile(r"Billing Period:\s*(?P<start>[\d/]+)\s*-\s*(?P<end>[\d/]+)", I),
    opening=re.compile(r"Previous Balance\s+(?P<amt>\S+)", I),
    closing=re.compile(r"New Balance\s+(?P<amt>\S+)", I),
    sections=[
        Section(re.compile(r"PAYMENTS AND CREDITS", I), +1),
        Section(re.compile(r"PURCHASES", I), -1),
        Section(re.compile(r"FEES AND INTEREST", I), -1),
    ],
    skip=re.compile(r"^(New Balance|Total |Page \d+ of \d+|EXAMPLE VISA CARD)", I),
)
