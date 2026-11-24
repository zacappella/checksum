"""Spending model, recurring charges, insights, charts, and the Cash flow / Trends / Insights pages. Synthetic data."""
import re
import unittest
from datetime import date
from itertools import count

from checksum.analytics import build, find_recurring, insights, merchant_key
from checksum.reconcile import SheetRow
from checksum.store import Store
from checksum.web import charts
from tests.test_web_store import Base

_ids = count(1)
CHECKING, SAVINGS, CARD, CARD2 = (1, "Checking", "bank"), (2, "Savings", "bank"), (3, "Visa", "card"), (4, "Travel Card", "card")


def T(acct, y, m, d, cents, desc):
    return dict(id=next(_ids), account_id=acct[0], account=acct[1], kind=acct[2], posted=date(y, m, d),
                amount_cents=cents, description=desc)


def St(acct, start, end, closing):
    return dict(account=acct[1], kind=acct[2], period_start=start, period_end=end, closing_cents=closing)


def months_statements(*accts, months=((2026, 7), (2026, 8), (2026, 9), (2026, 10)), closing=0):
    import calendar
    return [St(a, date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1]), closing) for a in accts for y, m in months]


class TestMerchantKey(unittest.TestCase):
    def test_names(self):
        for desc, key in [("ACH Withdrawal FIBERNET-INTERNET SVCS 800-555", "FIBERNET-INTERNET SVCS"),
                          ("FRESHMART #22 RIVERTON", "FRESHMART"),
                          ("POS BURGER BARN F54321 OF NY 000012345600", "BURGER BARN"),
                          ("TST*NOODLE BAR 1200 River Rd", "NOODLE BAR"),
                          ("1ST CLASS MOVING AND S140 WALNUT", "1ST CLASS"),
                          ("Debit BULKBARN *ANNUAL RENEWAL 600100200303", "BULKBARN")]:
            self.assertEqual(merchant_key(desc), key, desc)


class TestModel(unittest.TestCase):
    def test_flows_transfers_refunds_and_partial_months(self):
        bank = [T(CHECKING, 2026, 9, 2, 500000, "PAYROLL ACME"), T(SAVINGS, 2026, 9, 3, -90000, "SAVINGS FEE TEST"),
                T(CHECKING, 2026, 9, 4, -60000, "RENT CO"),
                T(CHECKING, 2026, 9, 5, -40000, "APPLECARD PAYMENT"), T(CARD, 2026, 9, 5, 40000, "Internet transfer from account"),
                T(CARD, 2026, 9, 10, -12000, "FRESHMART #1"), T(CARD, 2026, 9, 20, 2000, "FRESHMART #1 RETURN"),
                T(CHECKING, 2026, 9, 30, 12, "Dividend Deposit"),
                T(CHECKING, 2026, 10, 1, -100000, "Transfer to Share 0007"), T(SAVINGS, 2026, 10, 1, 100000, "Transfer from Share 0004")]
        a = build(bank, months_statements(CHECKING, SAVINGS, CARD, months=((2026, 9),)))
        sep = a.flows["2026-09"]
        self.assertEqual((sep.income, sep.spending), (500000, 160000))  # 900 + 600 + (120 - 20 refund); card payment isn't spending
        self.assertEqual({t.description: t.flow for t in a.txns if t.flow == "excluded"}.keys(),
                         {"APPLECARD PAYMENT", "Internet transfer from account", "Dividend Deposit",
                          "Transfer to Share 0007", "Transfer from Share 0004"})
        self.assertEqual(a.flows["2026-10"].spending, 0)
        self.assertEqual(a.flows["2026-10"].partial, ["Checking", "Savings", "Visa"])  # no October statements
        self.assertEqual(sep.partial, [])

    def test_a_rarely_used_account_doesnt_make_months_partial(self):
        bank = [T(CHECKING, 2026, 9, 4, -60000, "RENT CO"), T(CARD2, 2026, 9, 1, -9900, "ANNUAL MEMBERSHIP FEE")]
        stmts = months_statements(CHECKING, months=((2026, 9),)) + [St(CARD2, date(2026, 8, 17), date(2026, 9, 16), 9900)]
        self.assertEqual(build(bank, stmts).flows["2026-09"].partial, [])  # the card's missing days don't matter
        bank.append(T(CARD2, 2026, 9, 2, -500000, "BIG PURCHASE"))
        self.assertEqual(build(bank, stmts).flows["2026-09"].partial, ["Travel Card"])

    def test_categories_yours_then_sheet_then_learned(self):
        bank = [T(CARD, 2026, 9, 3, -4500, "GREENGROCER #12"), T(CARD, 2026, 10, 8, -3000, "GREENGROCER #12"),
                T(CARD, 2026, 10, 9, -1500, "MYSTERY SHOP"), T(CARD, 2026, 10, 10, -2500, "TOLL ROAD")]
        sheet = [SheetRow("t|1", "Sep", 2026, 9, 2, date(2026, 9, 3), True, -4500, "Greengrocer", "Groceries")]
        from checksum.reconcile import BankRow
        rows = [BankRow(f"x|{b['id']}", b["id"], b["account_id"], b["account"], b["posted"], b["amount_cents"], b["description"]) for b in bank]
        a = build(bank, months_statements(CARD), sheet, rows, [(2026, 9)], merchant_categories={"TOLL ROAD": "Car"})
        got = {t.description: (t.category, t.category_source) for t in a.txns if t.posted.month == 10 or t.posted.day == 3}
        self.assertEqual(got["GREENGROCER #12"], ("Groceries", "learned"))  # the Oct one; Sep is from the sheet
        self.assertEqual([t.category_source for t in a.txns if t.posted == date(2026, 9, 3)], ["sheet"])
        self.assertEqual(got["MYSTERY SHOP"], ("Uncategorized", "none"))
        self.assertEqual(got["TOLL ROAD"], ("Car", "yours"))
        self.assertEqual(a.flows["2026-10"].coverage, 5500 / 7000)

    def test_not_spending_category_removes_it(self):
        bank = [T(CHECKING, 2026, 9, 3, -5000000, "Outgoing Wire TITLE CO"), T(CHECKING, 2026, 9, 4, -1000, "CAFE")]
        a = build(bank, months_statements(CHECKING), merchant_categories={"OUTGOING WIRE": "Not spending"})
        self.assertEqual(a.flows["2026-09"].spending, 1000)

    def test_balances_by_month(self):
        a = build([T(CHECKING, 2026, 9, 1, -100, "X")],
                  [St(CHECKING, date(2026, 9, 1), date(2026, 9, 30), 123400), St(CARD, date(2026, 8, 17), date(2026, 9, 16), 5000)])
        self.assertEqual(a.balances, {"Checking": {"2026-09": 123400}, "Visa": {"2026-09": 5000}})


def monthly(desc, amounts, acct=CHECKING, day=13, start=(2026, 5)):
    y, m = start
    out = []
    for amt in amounts:
        out.append(T(acct, y, m, day, -amt, desc))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


class TestRecurringAndInsights(unittest.TestCase):
    def analysis(self, bank, months=((2026, 5), (2026, 6), (2026, 7), (2026, 8), (2026, 9), (2026, 10)), cats=None):
        return build(bank, months_statements(CHECKING, CARD, CARD2, months=months), merchant_categories=cats)

    def test_recurring_steady_monthly_but_not_a_frequent_store(self):
        bank = monthly("FIBERNET-INTERNET SVCS", [6999, 6999, 6999, 7099]) + monthly("NETFLIX.COM", [1549] * 5)
        for m in (5, 6, 7, 8):  # a convenience store: several visits a month at random amounts
            bank += [T(CARD, 2026, m, d, -a, "CORNER MART") for d, a in ((2, 349), (9, 4772), (20, 4780), (27, 512))]
        r = {x.merchant: x for x in find_recurring(self.analysis(bank).txns)}
        self.assertEqual(set(r), {"FIBERNET-INTERNET SVCS", "NETFLIX.COM"})
        self.assertTrue(r["FIBERNET-INTERNET SVCS"].increased)
        self.assertFalse(r["NETFLIX.COM"].increased)
        self.assertEqual(r["NETFLIX.COM"].annual_cents, 1549 * 12)

    def test_fee_and_wire_insights(self):
        bank = [T(CARD2, 2026, 9, 1, -9900, "ANNUAL MEMBERSHIP FEE"), T(CARD2, 2026, 7, 3, -2000, "COFFEE"),
                T(CHECKING, 2026, 5, 15, -2000, "Fee Withdrawal: Wire Transfer Fee"),
                T(CARD, 2026, 6, 27, -1875, "SPO*HARBORFEELGOODFO1200")]  # "FEELGOOD" is not a fee
        found = {i.title: i for i in insights(self.analysis(bank)) if i.kind == "fee"}
        self.assertEqual(set(found), {"Travel Card: $99.00 annual fee", "Wire transfer fee: $20.00 in 6 month(s)"})
        self.assertEqual(found["Travel Card: $99.00 annual fee"].annual_cents, 9900)
        self.assertIn("1 purchase(s) on this card", found["Travel Card: $99.00 annual fee"].detail)
        self.assertEqual(found["Wire transfer fee: $20.00 in 6 month(s)"].annual_cents, 4000)

    def test_spikes_need_categorized_history(self):
        cats = {"GROCER": "Groceries"}
        bank = [T(CARD, 2026, m, 5, -20000, "GROCER") for m in (7, 8, 9)] + [T(CARD, 2026, 10, 5, -45000, "GROCER")]
        spikes = [i for i in insights(self.analysis(bank, cats=cats)) if i.kind == "spike"]
        self.assertEqual([i.title for i in spikes], ["Groceries: $450.00 in 2026-10, typically $200.00"])
        self.assertIn("$250.00 more than usual", spikes[0].detail)
        # Same spike, but the earlier months are mostly uncategorized: no baseline, no claim.
        noisy = bank + [T(CARD, 2026, m, 9, -90000, "MYSTERY") for m in (7, 8, 9)]
        self.assertEqual([i for i in insights(self.analysis(noisy, cats=cats)) if i.kind == "spike"], [])

    def test_small_purchases_and_uncategorized(self):
        bank = [T(CARD, 2026, 10, d, -650, "BLUE MOOSE F54321") for d in (1, 5, 9, 14, 19, 25)]
        found = {i.kind: i for i in insights(self.analysis(bank))}
        self.assertEqual(found["small_purchases"].title, "Blue Moose: 6 small purchases in 90 days")
        self.assertEqual(found["small_purchases"].annual_cents, 3900 * 365 // 90 // 2)
        self.assertIn("$39.00 of spending has no category", found["uncategorized"].title)

    def test_fingerprints_are_stable(self):
        bank = [T(CARD2, 2026, 9, 1, -9900, "ANNUAL MEMBERSHIP FEE")]
        a = [i.fingerprint for i in insights(self.analysis(bank))]
        b = [i.fingerprint for i in insights(self.analysis([dict(bank[0], id=999)]))]
        self.assertEqual(a, b)


class TestCharts(unittest.TestCase):
    def test_bars_lines_spark_meter(self):
        svg = charts.bars(["Sep", "Oct<"], [("In", "s-in", [100000, 50000]), ("Out", "s-out", [80000, None])],
                          line=("Net", "s-net", [20000, -30000]), marks={1}, title="T & x")
        self.assertTrue(svg.startswith("<svg") and svg.endswith("</svg>"))
        self.assertIn("<title>Sep · In: $1,000.00</title>", svg)
        self.assertIn("Oct&lt;*", svg)  # escaped, marked partial
        self.assertIn("Net: -$300.00", svg)
        self.assertNotIn("style=", svg)  # the CSP forbids inline styles
        ln = charts.lines(["a", "b", "c"], [("Cash", "s-in", [100, None, 300])])
        self.assertEqual(ln.count("<polyline"), 0)  # a gap splits the line into single points
        self.assertEqual(ln.count("<circle"), 2)
        self.assertIn("<polyline", charts.spark([1, 5, 3], label="x"))
        self.assertIn('width="50.00"', charts.meter(50, 100))
        self.assertIn('width="0.00"', charts.meter(5, 0))
        self.assertEqual(charts.short_money(1234567), "$12k")


class PagesBase(Base):
    """A store with four months of synthetic history."""

    def setUp(self):
        super().setUp()
        with Store(self.db) as st:
            chk = st.create_account("Checking", "Bank", "bank", "me")
            card = st.create_account("Visa", "Bank", "card", "me")
            for y, m, last in ((2026, 7, 31), (2026, 8, 31), (2026, 9, 30), (2026, 10, 31)):
                for a, closing in ((chk, 300000 + m * 1000), (card, 20000)):
                    sid = st.conn.execute("INSERT INTO statements (account_id, source_sha256, period_start, period_end, opening_cents, "
                                          "closing_cents, txn_count, imported_at) VALUES (?,?,?,?,0,?,0,'t')",
                                          (a.id, "h", f"{y}-{m:02d}-01", f"{y}-{m:02d}-{last}", closing)).lastrowid
                    rows = ([(f"{y}-{m:02d}-02", 500000, "PAYROLL"), (f"{y}-{m:02d}-13", -6999 if m < 10 else -7099, "FIBERNET-INTERNET SVCS")]
                            if a is chk else
                            [(f"{y}-{m:02d}-05", -20000 if m < 10 else -45000, "GROCER #1"), (f"{y}-{m:02d}-09", -3000, "MYSTERY SHOP")])
                    for posted, cents, desc in rows:
                        st.conn.execute("INSERT INTO bank_txns (account_id, statement_id, posted, amount_cents, description, row_hash) "
                                        "VALUES (?,?,?,?,?,?)", (a.id, sid, posted, cents, desc, f"{posted}{desc}"))
            st.conn.execute("INSERT INTO bank_txns (account_id, statement_id, posted, amount_cents, description, row_hash) "
                            "VALUES (?,?,?,?,?,?)", (card.id, sid, "2026-10-20", -9900, "ANNUAL MEMBERSHIP FEE", "fee"))
            st.conn.commit()
            st.set_merchant_category("GROCER", "Groceries")
            st.set_merchant_category("FIBERNET-INTERNET SVCS", "Utilities")

    def get(self, url, **q):
        r = self.client.get(url, query_string=q)
        return r.status_code, r.get_data(as_text=True)


class TestPages(PagesBase):
    def test_cashflow(self):
        code, html = self.get("/cashflow")
        self.assertEqual(code, 200)
        self.assertIn("Cash flow <span class=\"muted-h\">October 2026</span>", html)
        self.assertIn('<a href="/cashflow?month=2026-10" aria-current="page">Month</a>', html)
        self.assertIn('href="/cashflow?month=2026-09" aria-label="Previous month"', html)
        self.assertIn('<span class="step off" aria-hidden="true">&rsaquo;</span>', html)  # October is the latest
        self.assertIn('<rect class="hl"', html)  # the chosen month is highlighted in the chart
        self.assertIn("<title>Oct · Spending: $649.99</title>", html)  # 450 + 30 + 70.99 + the 99.00 annual fee
        self.assertIn("Groceries", html)
        self.assertIn("MYSTERY SHOP", html)  # largest transactions
        self.assertIn('name="merchant" value="MYSTERY SHOP"', html)  # categorize it
        self.assertIn("Balances over time", html)
        self.assertEqual(self.get("/cashflow", month="2025-01")[0], 404)

    def test_cashflow_categories_open_to_their_charges(self):
        html = self.get("/cashflow", month="2026-10")[1]
        groceries = html.split('id="cat-groceries"')[1].split("</details>")[0]
        self.assertEqual(groceries.count('<td class="nowrap">'), 1)  # just October's
        self.assertIn("-$450.00", groceries)
        self.assertIn('value="/cashflow?open=Groceries&amp;month=2026-10#cat-groceries"', groceries)
        self.assertIn('id="cat-groceries" open', self.get("/cashflow", month="2026-10", open="Groceries")[1])

    def test_assigning_a_category_updates_everything(self):
        r = self.post("/merchants/category", {"merchant": "MYSTERY SHOP", "category": "Fun", "next": "/cashflow?month=2026-09"})
        self.assertEqual((r.status_code, r.headers["Location"]), (302, "/cashflow?month=2026-09"))
        _, html = self.get("/cashflow")
        self.assertNotIn("Give these merchants a category", html)  # nothing uncategorized left
        fun = html.split('id="cat-fun"')[1].split("</details>")[0]  # its charges, under the new category
        self.assertIn("MYSTERY SHOP", fun)
        self.assertIn('<span class="pill src">set for the merchant</span>', fun)
        r = self.post("/merchants/category", {"merchant": "MYSTERY SHOP", "category": "Fun", "next": "https://evil.example"})
        self.assertEqual(r.headers["Location"], "/cashflow")
        self.assertEqual(self.post("/merchants/category", {"merchant": "", "category": "x"}).status_code, 400)
        self.assertEqual(self.post("/merchants/category", {"merchant": "A", "category": "x"}, csrf="bad").status_code, 403)

    def test_trends(self):
        code, html = self.get("/trends")
        self.assertEqual(code, 200)
        self.assertIn('class="chip up">+125%', html)  # Groceries 450 vs 200
        self.assertIn("Fibernet-internet Svcs", html)  # recurring
        self.assertIn('class="chip up">price up', html)
        self.assertIn('class="spark"', html)
        # The $99 annual fee (Fees, by rule) is in a category that's usually $0: flagged, and linked to its charges.
        fees = html.split('title="See the charges">Fees</a>')[0].rsplit("<tr", 1)[1]
        self.assertIn('class="flag"', fees)
        self.assertIn('href="/cashflow?month=2026-10&amp;open=Fees#cat-fees"', fees)
        self.assertIn('class="chip warn"', html.split('title="See the charges">Fees</a>')[1].split("</tr>")[0])

    def test_trends_small_new_spending_and_no_history(self):
        with Store(self.db) as st:
            sid = st.conn.execute("SELECT id FROM statements ORDER BY period_end DESC LIMIT 1").fetchone()["id"]
            acct = st.conn.execute("SELECT account_id FROM statements WHERE id=?", (sid,)).fetchone()[0]
            st.conn.execute("INSERT INTO bank_txns (account_id, statement_id, posted, amount_cents, description, row_hash) "
                            "VALUES (?,?,?,?,?,?)", (acct, sid, "2026-10-22", -1200, "PETCO 77", "petco"))
            st.conn.commit()
        row = self.get("/trends")[1].split('title="See the charges">Pets</a>')[1].split("</tr>")[0]
        self.assertIn(">New</span>", row)  # under $50: noted, not highlighted

    def test_insights_decisions_and_whatif(self):
        code, html = self.get("/insights")
        self.assertEqual(code, 200)
        self.assertIn("Visa: $99.00 annual fee", html)
        self.assertIn("Fibernet-internet Svcs went up: $69.99 to $70.99", html)
        self.assertIn("Groceries: $450.00 in 2026-10, typically $200.00", html)
        self.assertNotIn("Grocer went up", html)  # $200 -> $450 at a grocer isn't a price rise
        fps = re.findall(r'name="fingerprint" value="([0-9a-f]+)"', html)
        self.post("/insights/decide", {"fingerprint": fps[0], "decision": "dismissed"})
        self.post("/insights/decide", {"fingerprint": fps[1], "decision": "snoozed"})
        _, html = self.get("/insights")
        self.assertIn("Dismissed or set aside (2)", html)
        self.assertIn("back on ", html)
        self.post("/insights/decide", {"fingerprint": fps[0], "decision": "reopen"})
        self.assertIn("Dismissed or set aside (1)", self.get("/insights")[1])
        self.assertEqual(self.post("/insights/decide", {"fingerprint": "0" * 24, "decision": "dismissed"}).status_code, 400)
        _, html = self.get("/insights", cat="Groceries", pct="50")
        self.assertIn("$141.66 a month, $1,699.92 a year.", html)  # (200 + 200 + 450) / 3 = 283.33 * 50%
        self.assertEqual(self.get("/insights", cat="Nope")[0], 400)
        self.assertEqual(self.get("/insights", cat="Groceries", pct="x")[0], 400)
        self.assertIn("idea(s) for spending less", self.get("/")[1])  # on the Overview

    def test_snooze_expires(self):
        from datetime import timedelta
        with Store(self.db) as st:
            st.decide_insight("abc", "snoozed", "x", today=date(2026, 1, 1))
            self.assertIn("abc", st.insight_decisions(today=date(2026, 1, 30)))
            self.assertNotIn("abc", st.insight_decisions(today=date(2026, 1, 1) + timedelta(days=30)))


class TestEmptyPages(Base):
    def test_empty(self):
        for url in ("/cashflow", "/trends"):
            self.assertIn("Nothing to show yet", self.client.get(url).get_data(as_text=True))
        self.assertIn("Nothing to look at right now", self.client.get("/insights").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()


class TestRecurringStreams(unittest.TestCase):
    def setUp(self):
        self.stmts = months_statements(CHECKING, CARD, months=((2026, 5), (2026, 6), (2026, 7), (2026, 8), (2026, 9), (2026, 10)))

    def test_one_servicer_two_loans_two_streams_with_their_own_names(self):
        bank = monthly("DEPT EDUCATION STUDENT LN", [21500] * 6, day=29) + monthly("DEPT EDUCATION STUDENT LN", [41250] * 6, day=28)
        names = [("DEPT EDUCATION", 21500, "Alex's student loan"), ("DEPT EDUCATION", 41250, "Sam's student loan")]
        a = build(bank, self.stmts, recurring_names=names)
        got = {r.typical_cents: (r.display, r.day) for r in a.recurring}
        self.assertEqual(got, {21500: ("Alex's student loan", 29), 41250: ("Sam's student loan", 28)})
        self.assertEqual({t.label for t in a.txns}, {"Alex's student loan", "Sam's student loan"})

    def test_a_name_survives_a_small_price_change_but_not_a_different_charge(self):
        bank = monthly("NETFLIX.COM", [1549, 1549, 1549, 1699, 1699, 1699])
        self.assertEqual(build(bank, self.stmts, recurring_names=[("NETFLIX.COM", 1549, "Netflix")]).recurring[0].name, "Netflix")
        self.assertIsNone(build(bank, self.stmts, recurring_names=[("NETFLIX.COM", 999, "Other")]).recurring[0].name)

    def test_habits_are_not_recurring_and_stopped_streams_are_flagged(self):
        pizza = [T(CARD, 2026, m, 9, -a, "PIZZA PLACE") for m, a in ((5, 4691), (6, 4374), (7, 4870), (8, 5112), (9, 4490))]
        loan = monthly("SOLAR LEASE CO", [8500] * 4, day=2)  # May-Aug, then nothing
        a = build(pizza + loan + [T(CHECKING, 2026, 10, 30, -100, "LAST THING")], self.stmts)
        self.assertEqual([r.merchant for r in a.recurring], ["SOLAR LEASE"])
        r = a.recurring[0]
        self.assertEqual((r.next_date, r.stopped(a.as_of)), (date(2026, 9, 2), True))
        self.assertFalse(r.stopped(date(2026, 9, 5)))

    def test_sheet_line_comes_from_reconciliation(self):
        from checksum.reconcile import BankRow
        bank = monthly("EVERGREEN AUTO FINANCE", [41236] * 3, day=3, start=(2026, 8))
        sheet = [SheetRow(f"t|{m}", f"M{m}", 2026, m, 2, date(2026, m, 1), False, -41236, "Evergreen Auto", "Car") for m in (8, 9, 10)]
        rows = [BankRow(f"x|{b['id']}", b["id"], b["account_id"], b["account"], b["posted"], b["amount_cents"], b["description"]) for b in bank]
        a = build(bank, self.stmts, sheet, rows, [(2026, 8), (2026, 9), (2026, 10)])
        self.assertEqual(a.recurring[0].sheet, ["Evergreen Auto · Car · Monthly"])
        self.assertEqual(a.recurring[0].category, "Car")


class TestRecurringNames(PagesBase):
    def test_store_replace_and_clear(self):
        with Store(self.db) as st:
            st.set_recurring_name("DEPT EDUCATION", 21500, "Loan A")
            st.set_recurring_name("DEPT EDUCATION", 41250, "Loan B")
            st.set_recurring_name("DEPT EDUCATION", 21800, "Loan A, renamed")  # within 15%: replaces Loan A
            self.assertEqual(sorted(n for *_, n in st.recurring_names()), ["Loan A, renamed", "Loan B"])
            st.set_recurring_name("DEPT EDUCATION", 41250, "")
            self.assertEqual([n for *_, n in st.recurring_names()], ["Loan A, renamed"])
            for bad in (("", 100, "x"), ("M", 100, "x" * 61), ("M", -5, "x")):
                with self.assertRaises(Exception):
                    st.set_recurring_name(*bad)

    def test_naming_from_the_trends_page(self):
        _, html = self.get("/trends")
        self.assertIn('<h2 id="recurring">', html)
        anchor = re.search(r'name="merchant" value="FIBERNET-INTERNET SVCS">\s*<input type="hidden" name="anchor" value="(\d+)"', html).group(1)
        r = self.post("/recurring/name", {"merchant": "FIBERNET-INTERNET SVCS", "anchor": anchor, "name": "Home internet",
                                          "next": "/trends#r-1"})
        self.assertEqual((r.status_code, r.headers["Location"]), (302, "/trends#r-1"))
        _, html = self.get("/trends")
        self.assertIn("<h3>Home internet", html)
        self.assertIn("Fibernet-internet Svcs &middot; Checking", html)  # the bank's name stays visible
        self.assertIn("Home internet went up", self.get("/insights")[1])  # used in Insights too
        self.assertEqual(self.post("/recurring/name", {"merchant": "X", "anchor": "abc", "name": "n"}).status_code, 400)
        r = self.post("/recurring/name", {"merchant": "X", "anchor": "100", "name": "n", "next": "//evil.example"})
        self.assertEqual(r.headers["Location"], "/trends#recurring")


class TestPriceRiseStaysVisible(unittest.TestCase):
    def test_rise_two_months_ago_is_still_flagged(self):
        bank = monthly("STREAMLY.COM", [1549, 1549, 1549, 1549, 1699, 1699], acct=CARD)
        r = build(bank, months_statements(CARD, months=((2026, 5), (2026, 6), (2026, 7), (2026, 8), (2026, 9), (2026, 10)))).recurring[0]
        self.assertEqual((r.previous_cents, r.last_cents, r.increased), (1549, 1699, True))


class TestProvisionalMonths(unittest.TestCase):
    def test_spending_log_figures_and_baselines(self):
        bank = [T(CARD, 2026, m, 5, -20000, "GROCER") for m in (8, 9, 10)]
        stmts = months_statements(CARD, months=((2026, 8), (2026, 9), (2026, 10)))
        sheet = [SheetRow("n|1", "Nov", 2026, 11, 2, date(2026, 11, 3), True, -45000, "Grocer", "Groceries"),
                 SheetRow("n|2", "Nov", 2026, 11, 3, date(2026, 11, 4), True, 2000, "Grocer", "Copay Refund"),
                 SheetRow("n|3", "Nov", 2026, 11, 4, date(2026, 11, 7), True, 300000, "Employer", "Salary"),
                 SheetRow("n|4", "Nov", 2026, 11, 5, date(2026, 11, 8), True, -50000, "Savings", "Savings")]
        a = build(bank, stmts, sheet, [], [(2026, 11)], merchant_categories={"GROCER": "Groceries"},
                  covered_until=date(2026, 10, 31))
        nov = a.flows["2026-11"]
        self.assertTrue(nov.provisional)
        self.assertEqual((nov.income, nov.spending, nov.partial), (300000, 43000, []))  # refund reduces; savings isn't spending
        self.assertEqual(nov.by_category, {"Groceries": 45000, "Copay Refund": -2000})
        self.assertEqual(a.typical("Groceries", "2026-12"), (20000, 3))  # November never counts toward typical
        spike = [i for i in insights(a) if i.kind == "spike"]
        self.assertIn("figures come from your spending log", spike[0].detail)

    def test_months_without_spending_are_not_typical(self):
        bank = [T(CARD, 2026, m, 5, -20000, "GROCER") for m in (8, 9)]
        stmts = months_statements(CARD, months=((2026, 7), (2026, 8), (2026, 9)))  # July: a statement, no spending
        a = build(bank, stmts, merchant_categories={"GROCER": "Groceries"})
        self.assertEqual(a.typical("Groceries", "2026-10"), (20000, 2))


class TestWithoutASpendingLog(PagesBase):
    """Statements with no spending log, or with months the log doesn't cover, must not look like errors."""

    def app_without_log(self):
        from checksum.config import NoSpendingLog
        from checksum.web import create_app
        from tests.test_web import TOKEN

        def none():
            raise NoSpendingLog("No config file at /x.")
        c = create_app(TOKEN, db_path=self.db, config_loader=none).test_client()
        self.login(c)
        return c

    def test_no_log_is_optional_not_an_error(self):
        c = self.app_without_log()
        home = c.get("/").get_data(as_text=True)
        self.assertNotIn("Getting started", home)  # statements are imported; the log steps aren't required
        self.assertNotIn("never been synced", home)
        self.assertIn("None set up. It's optional", home)
        sheet = c.get("/sheet").get_data(as_text=True)
        self.assertIn("No spending log set up.", sheet)
        self.assertNotIn("Not configured", sheet)
        self.assertIn("Reconcile compares a spending log with", c.get("/reconcile").get_data(as_text=True))
        trends = c.get("/trends").get_data(as_text=True)
        self.assertNotIn("<dt>In your sheet</dt>", trends)
        self.assertNotIn("<strong>In your sheet</strong>", trends)
        self.assertNotIn("not found", trends)

    def test_a_broken_config_is_still_an_error(self):
        import tempfile
        from pathlib import Path
        from checksum.config import ConfigError, NoSpendingLog, load_sheet_config
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.toml"
            with self.assertRaises(NoSpendingLog):
                load_sheet_config(p)
            p.write_text("[statements]\nfolder = '/x'\n")
            with self.assertRaises(NoSpendingLog):
                load_sheet_config(p)
            p.write_text("not = [toml")
            with self.assertRaises(ConfigError) as cm:
                load_sheet_config(p)
            self.assertNotIsInstance(cm.exception, NoSpendingLog)

    def sync_tab(self, name, text="Date,Cost,Merchant\n3,5.00,Somewhere\n"):
        (self.csv / f"{name}.csv").write_text(text)
        self.post("/sheet/sync", {"force": "1"})

    def test_recurring_charge_missing_from_a_logged_month_is_flagged(self):
        self.sync_tab("Oct 2026")  # the internet bill is charged in October but isn't in the log: a real gap
        html = self.get("/trends")[1]
        self.assertIn('<span class="out">not logged</span>', html)
        self.assertIn("(in 1 month(s) you logged)", html)

    def test_recurring_charge_in_untracked_months_is_not_an_error(self):
        self.sync_tab("Jun 2026")  # the log covers none of the bill's months (July-October)
        html = self.get("/trends")[1]
        self.assertNotIn('<span class="out">not logged</span>', html)
        self.assertIn("no spending log for those months", html)

    def test_reconcile_names_months_without_a_log_tab(self):
        self.sync_tab("Sep 2026")
        html = self.get("/reconcile")[1]
        self.assertIn("Not tracked in your spending log, so not reconciled: 2026-07 – 2026-08, 2026-10.", html)
