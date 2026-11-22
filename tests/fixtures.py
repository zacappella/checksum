"""Synthetic statement PDFs. No real data anywhere in this repo's tests."""
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

LINES_PER_PAGE = 40


def render(lines: list[str], path: str, footer_prefix: str = "") -> None:
    c = canvas.Canvas(path, pagesize=letter)
    pages = [lines[i:i + LINES_PER_PAGE] for i in range(0, len(lines), LINES_PER_PAGE)] or [[]]
    for n, chunk in enumerate(pages, 1):
        y = 750
        if n > 1:  # repeated page header, as real statements do
            c.drawString(50, y, f"{footer_prefix}Statement continued")
            y -= 16
        for line in chunk:
            c.drawString(50, y, line)
            y -= 16
        c.drawString(50, 30, f"Page {n} of {len(pages)}")
        c.showPage()
    c.save()


def checking_lines(closing="$2,796.25", drop=None, bad_line=None, extra_coffees=0):
    out = [
        "ACME CREDIT UNION",
        "Checking Account Statement",
        "Statement Period: 01/01/2026 - 01/31/2026",
        "Beginning Balance $1,000.00",
        "DEPOSITS AND CREDITS",
        "01/02 PAYROLL DEPOSIT ACME CORP 2,500.00",
        "01/15 INTEREST PAID 0.42",
        "Total Deposits 2,500.42",
        "WITHDRAWALS AND DEBITS",
        "01/03 GROCERY MART #123 84.17",
        "01/05 ELECTRIC CO ONLINE PMT 120.00",
        "CONFIRMATION 998877",
        "01/09 CARD PAYMENT EXAMPLE VISA 500.00",
    ]
    out += ["01/20 COFFEE SHOP 4.50"] * extra_coffees
    if bad_line:
        out.append(bad_line)
    out += [
        "DAILY BALANCE SUMMARY",
        "01/02 3,500.00",
        "01/03 3,415.83",
        f"Ending Balance {closing}",
    ]
    if drop:
        out = [x for x in out if not x.startswith(drop)]
    return out


def card_lines():
    return [
        "EXAMPLE VISA CARD",
        "Billing Period: 12/16/2025 - 01/15/2026",
        "Previous Balance $1,200.00",
        "PAYMENTS AND CREDITS",
        "12/20 PAYMENT THANK YOU -500.00",
        "PURCHASES",
        "12/28 AMAZON MKTPLACE 45.99",
        "01/03 RESTAURANT XYZ 62.10",
        "NEW YORK NY",
        "FEES AND INTEREST",
        "01/15 INTEREST CHARGED 18.50",
        "New Balance $826.59",
    ]
