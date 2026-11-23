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


def signed_running_balance_lines():
    """No sections; amounts printed signed; a running-balance column follows the amount (amount_index=-2)."""
    return [
        "BETA BANK", "Account Summary", "Period: 02/01/2026 to 02/28/2026", "Opening balance $1,000.00",
        "Date Description Amount Balance",
        "02/02 PAYROLL DEPOSIT 2,500.00 3,500.00",
        "02/03 GROCERY MART -84.17 3,415.83",
        "02/05 ELECTRIC CO -120.00 3,295.83",
        "02/10 RENT PAYMENT -1,200.00 2,095.83",
        "Closing balance $2,095.83",
    ]


def titlecase_lines():
    """Title Case section headers, a trailing closing-balance line and a daily summary table to ignore."""
    return [
        "GAMMA BANK", "Statement Period: 03/01/2026 - 03/31/2026", "Beginning Balance $500.00",
        "Deposits and Other Credits",
        "03/01 Direct Deposit Employer 2,000.00",
        "03/15 Transfer From Savings 300.00",
        "Checks and Withdrawals",
        "03/04 Check 1001 250.00",
        "03/06 Debit Card Purchase Coffee Co 12.35",
        "03/20 Online Bill Pay Utility 140.00",
        "Ending Balance $2,397.65",
        "Daily Ledger Summary",
        "03/01 2,500.00",
        "03/04 2,250.00",
    ]


def two_date_card_lines():
    """Trans date + post date columns; purchases printed positive, payment printed negative; one section."""
    return [
        "DELTA CARD SERVICES", "Billing Period: 12/16/2025 - 01/15/2026", "Previous Balance $300.00",
        "Transactions",
        "12/19 12/20 GAS STATION 40.00",
        "01/02 01/03 PAYMENT RECEIVED -300.00",
        "01/10 01/11 GROCERY 55.50",
        "New Balance $95.50",
    ]
