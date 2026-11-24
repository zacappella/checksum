"""Money parsing. Amounts are integer cents, never floats."""
import re
from decimal import Decimal

# A money token: optional ( or -, optional $, digits with optional thousands
# separators (or none: ".32", as some banks print cents), exactly two decimals, optional ) or trailing -.
MONEY_RE = re.compile(
    r"(?<![\w.])\(?-?\$?(?:\d{1,3}(?:,\d{3})+|\d+)?\.\d{2}\)?-?(?![\w.])"
)


def parse_money(token: str) -> int:
    """'$1,234.56' -> 123456, '(12.34)' / '-12.34' / '12.34-' -> -1234."""
    t = token.strip()
    negative = (t.startswith("(") and t.endswith(")")) or t.startswith("-") or t.endswith("-")
    digits = re.sub(r"[()$,\-\s]", "", t)
    if not re.fullmatch(r"\d*\.\d{2}", digits):
        raise ValueError(f"not a money token: {token!r}")
    cents = int((Decimal(digits) * 100).to_integral_value())
    return -cents if negative else cents


def fmt_cents(cents: int | None) -> str:
    if cents is None:
        return "n/a"
    sign = "-" if cents < 0 else ""
    return f"{sign}${abs(cents) // 100:,}.{abs(cents) % 100:02d}"
