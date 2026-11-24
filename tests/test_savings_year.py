"""Saved money (savings accounts and savings categories) and the Year page. Synthetic data only."""
import unittest
from datetime import date

from checksum.analytics import build
from checksum.categories import is_savings
from checksum.reconcile import SheetRow
from checksum.store import Account, Store
from tests.test_analytics import CARD, CHECKING, SAVINGS, PagesBase, T, months_statements

SEP = ((2026, 9),)


class TestSaved(unittest.TestCase):
    def build(self, bank, **kw):
        return build(bank, months_statements(CHECKING, SAVINGS, CARD, months=SEP), savings_accounts={SAVINGS[0]}, **kw)

    def test_transfers_into_savings_are_saved_not_spent(self):
        bank = [T(CHECKING, 2026, 9, 1, 500000, "PAYROLL ACME"),
                T(CHECKING, 2026, 9, 2, -80000, "Transfer to Share 0002"), T(SAVINGS, 2026, 9, 2, 80000, "Transfer from Share 0001"),
                T(SAVINGS, 2026, 9, 20, -30000, "Transfer to Share 0001"), T(CHECKING, 2026, 9, 20, 30000, "Transfer from Share 0002"),
                T(SAVINGS, 2026, 9, 30, 1234, "Dividend Deposit"),
                T(CHECKING, 2026, 9, 10, -12000, "CORNER GROCER")]
        f = self.build(bank).flows["2026-09"]
        self.assertEqual((f.income, f.spending, f.to_savings, f.net, f.everyday), (500000, 12000, 50000, 488000, 438000))

    def test_paycheck_into_savings_is_income_and_saved(self):
        f = self.build([T(SAVINGS, 2026, 9, 1, 100000, "DIRECT DEPOSIT ACME")]).flows["2026-09"]
        self.assertEqual((f.income, f.to_savings), (100000, 100000))

    def test_savings_categories_for_accounts_not_imported(self):
        bank = [T(CHECKING, 2026, 9, 3, -25000, "BROKERCO BUY"), T(CHECKING, 2026, 9, 4, 5000, "BROKERCO SELL")]
        a = self.build(bank, merchant_categories={"BROKERCO BUY": "Investment", "BROKERCO SELL": "Transfer from savings"})
        f = a.flows["2026-09"]
        self.assertEqual((f.spending, f.income, f.to_savings), (0, 0, 20000))
        self.assertTrue(all(t.flow == "excluded" for t in a.txns))

    def test_a_categorized_transfer_to_an_imported_account_counts_once(self):
        bank = [T(CHECKING, 2026, 9, 2, -80000, "Transfer to Share 0002"), T(SAVINGS, 2026, 9, 2, 80000, "Transfer from Share 0001")]
        a = self.build(bank, merchant_categories={"Transfer to": "Savings", "Transfer from": "Savings"})
        self.assertEqual(a.flows["2026-09"].to_savings, 80000)

    def test_months_from_the_spending_log(self):
        sheet = [SheetRow("n|1", "Nov", 2026, 11, 2, date(2026, 11, 3), True, -50000, "Credit union", "Savings"),
                 SheetRow("n|2", "Nov", 2026, 11, 3, date(2026, 11, 9), True, 20000, "Credit union", "Transfer from savings"),
                 SheetRow("n|3", "Nov", 2026, 11, 4, date(2026, 11, 15), True, 300000, "Acme", "Salary")]
        a = build([T(CARD, 2026, 10, 5, -2000, "GROCER")], months_statements(CARD, months=((2026, 10),)), sheet, [],
                  [(2026, 11)], covered_until=date(2026, 10, 31))
        f = a.flows["2026-11"]
        self.assertEqual((f.to_savings, f.income, f.spending, f.income_by), (30000, 300000, 0, {"Salary": 300000}))

    def test_labels(self):
        self.assertTrue(all(is_savings(x) for x in ("Savings", "savings transfer", "Investments")))
        self.assertFalse(is_savings("Transfer"))


class TestAccounts(unittest.TestCase):
    def test_savings_by_name_unless_set(self):
        acct = lambda name, kind="bank", s=None: Account(1, name, "X", kind, "me", None, "t", s)
        self.assertTrue(acct("Joint Savings").is_savings)
        self.assertTrue(acct("Money Market 0007").is_savings)
        self.assertFalse(acct("Joint checking").is_savings)
        self.assertFalse(acct("Savings Rewards Visa", "card").is_savings)
        self.assertFalse(acct("Joint Savings", s=0).is_savings)
        self.assertTrue(acct("Mortgage share", s=1).is_savings)


class TestPages(PagesBase):
    def test_account_setting_and_list(self):
        with Store(self.db) as st:
            chk = st.find_account("Checking")
            self.assertIsNone(chk.savings_setting)
        r = self.post(f"/accounts/{chk.id}/edit", {"name": "Checking", "institution": "Bank", "kind": "bank", "owner": "me",
                                                   "last4": "", "savings": "1"})
        self.assertEqual(r.status_code, 302)
        with Store(self.db) as st:
            self.assertTrue(st.find_account("Checking").is_savings)
            st.update_account(chk.id, name="Renamed")  # other edits keep the setting
            self.assertEqual(st.find_account("Renamed").savings_setting, 1)
        self.assertIn(">Savings<", self.get("/accounts")[1])
        self.assertIn('<option value="1" selected>', self.get(f"/accounts/{chk.id}")[1])

    def test_year_view(self):
        code, html = self.get("/cashflow", view="year")
        self.assertEqual(code, 200)
        self.assertIn("Cash flow <span class=\"muted-h\">2026</span>", html)
        self.assertIn('<a href="/cashflow?view=year&amp;year=2026" aria-current="page">Year</a>', html)
        self.assertIn('<a href="/cashflow?month=2026-10">Month</a>', html)  # back to the year's latest month
        self.assertIn("$20,000.00</strong><span>money in", html)  # 4 x 5,000 payroll
        self.assertIn("Where 2026's money went", html)
        self.assertIn('<span class="name">Groceries</span>', html)
        self.assertIn("2026-07", html)
        self.assertEqual(self.get("/cashflow", view="year", year="1999")[0], 404)
        # The old Year page's links still work.
        r = self.client.get("/year?year=2026&open=Groceries")
        self.assertEqual((r.status_code, r.headers["Location"]), (301, "/cashflow?view=year&year=2026&open=Groceries"))
        self.assertIn("saved", self.get("/cashflow")[1])

    def test_categories_open_to_their_charges_and_fix_them(self):
        html = self.get("/cashflow", view="year")[1]
        groceries = html.split('id="cat-groceries"')[1].split("</details>")[0]
        self.assertEqual(groceries.count('<td class="nowrap">'), 4)  # July to October
        self.assertIn("-$1,050.00", groceries)  # the entries add up to the total
        self.assertIn('<span class="pill src">set for the merchant</span>', groceries)
        self.assertIn('<span class="merchant">Grocer</span>', groceries)
        self.assertIn(">Merchant (4)</button>", groceries)
        self.assertIn('value="/cashflow?open=Groceries&amp;view=year&amp;year=2026#cat-groceries"', groceries)
        self.assertNotIn('id="cat-groceries" open', html)
        self.assertIn('id="cat-groceries" open', self.get("/cashflow", view="year", open="Groceries")[1])
        with Store(self.db) as st:
            txn = st.conn.execute("SELECT id FROM bank_txns WHERE description='MYSTERY SHOP' LIMIT 1").fetchone()["id"]
        r = self.post("/transactions/category", {"txn": str(txn), "category": "Hobbies",
                                                 "next": "/cashflow?view=year&year=2026&open=Hobbies#cat-hobbies"})
        self.assertEqual(r.headers["Location"], "/cashflow?view=year&year=2026&open=Hobbies#cat-hobbies")
        html = self.get("/cashflow", view="year", open="Hobbies")[1]
        hobbies = html.split('id="cat-hobbies" open')[1].split("</details>")[0]
        self.assertIn("MYSTERY SHOP", hobbies)
        uncategorized = html.split('id="cat-uncategorized"')[1].split("</details>")[0]
        self.assertIn("4 transactions in 2 categories:", uncategorized)  # the other three are still uncategorized
        self.assertIn("set on this charge", hobbies)

    def test_money_in_opens_and_can_be_fixed(self):
        html = self.get("/cashflow", view="year")[1]
        block = html.split('id="in-income"')[1].split("</details>")[0]
        self.assertEqual(block.count('<td class="nowrap">'), 4)  # the four paychecks
        self.assertIn("+$20,000.00", block)
        with Store(self.db) as st:
            pay = st.conn.execute("SELECT id FROM bank_txns WHERE description='PAYROLL' LIMIT 1").fetchone()["id"]
        r = self.post("/transactions/category", {"txn": str(pay), "category": "Salary",
                                                 "next": "/cashflow?view=year&year=2026&open=in:Salary#in-salary"})
        self.assertEqual(r.headers["Location"], "/cashflow?view=year&year=2026&open=in:Salary#in-salary")
        html = self.get("/cashflow", view="year", open="in:Salary")[1]
        self.assertIn('id="in-salary" open', html)
        self.assertIn("+$5,000.00", html.split('id="in-salary"')[1].split("</details>")[0])

    def test_year_page_empty(self):
        with Store(self.db) as st:
            st.conn.execute("DELETE FROM bank_txns")
            st.conn.execute("DELETE FROM statements")
            st.conn.commit()
        self.assertIn("Nothing to show yet", self.get("/cashflow", view="year")[1])
        self.assertIn("Nothing to show yet", self.get("/cashflow")[1])


if __name__ == "__main__":
    unittest.main()


class TestBalanceCheck(unittest.TestCase):
    def test_saved_adds_up_to_the_change_in_balances(self):
        from checksum.analytics import balance_check
        bank = [T(CHECKING, 2026, 9, 1, 500000, "PAYROLL ACME"),
                T(CHECKING, 2026, 9, 2, -80000, "Transfer to Share 0002"), T(SAVINGS, 2026, 9, 2, 80000, "Transfer from Share 0001"),
                T(CHECKING, 2026, 9, 5, -40000, "ACME CARD AUTOPAY"),  # a card payment by description, card not imported
                T(CHECKING, 2026, 9, 6, -25000, "LOANCO PAYOFF"),  # categorized Not spending below
                T(SAVINGS, 2026, 9, 30, 1234, "Dividend Deposit"),
                T(CARD, 2026, 9, 10, -12000, "CORNER GROCER"), T(CARD, 2026, 9, 28, 30000, "Payment Thank You"),
                T(CHECKING, 2026, 9, 28, -30000, "VISA CARD PAYMENT")]
        a = build(bank, months_statements(CHECKING, SAVINGS, CARD, months=SEP), savings_accounts={SAVINGS[0]},
                  merchant_categories={"LOANCO PAYOFF": "Not spending"})
        c = balance_check(a, ["2026-09"])
        self.assertEqual((c.saved, c.interest, c.outside, c.in_transit), (488000, 1234, -65000, 0))
        self.assertEqual((c.bank_change, c.card_change), (406234, 18000))  # 5000+-800+800-400-250+12.34-300; card paid down 300-120
        self.assertEqual(c.saved + c.interest + c.outside + c.in_transit, c.total)
        self.assertEqual({(cat, v) for _, cat, _, v in c.outside_items},
                         {("Not spending", -25000), ("transfer or card payment (by description)", -40000)})
        self.assertIsNone(balance_check(a, ["2026-10"]))

    def test_your_category_beats_a_description_guess_but_not_a_matched_transfer(self):
        bank = [T(CHECKING, 2026, 9, 5, -40000, "LOANCO AUTOPAY"),  # set aside by the "autopay" pattern
                T(CHECKING, 2026, 9, 6, -30000, "VISA CARD PAYMENT"), T(CARD, 2026, 9, 6, 30000, "Payment Thank You")]
        a = build(bank, months_statements(CHECKING, CARD, months=SEP),
                  merchant_categories={"LOANCO AUTOPAY": "Loan", "VISA CARD": "Loan", "PAYMENT THANK": "Loan"})
        got = {t.description: t.flow for t in a.txns}
        self.assertEqual(got["LOANCO AUTOPAY"], "spending")
        self.assertEqual((got["VISA CARD PAYMENT"], got["Payment Thank You"]), ("excluded", "excluded"))
        self.assertEqual(a.flows["2026-09"].by_category, {"Loan": 40000})  # no such month (or only spending-log months): nothing to check


class TestBalanceCheckPage(PagesBase):
    def test_on_cash_flow(self):
        html = self.get("/cashflow", month="2026-10")[1]
        section = html.split('id="balances"')[1].split("</section>")[0]
        self.assertIn("Saved vs your balances", section)
        self.assertIn("Change in what you have", section)
        self.assertIn("Card balances", section)

    def test_money_to_accounts_not_imported_can_be_recategorized(self):
        with Store(self.db) as st:
            chk = st.find_account("Checking")
            sid = st.conn.execute("SELECT id FROM statements WHERE account_id=? ORDER BY period_end DESC LIMIT 1", (chk.id,)).fetchone()[0]
            st.conn.execute("INSERT INTO bank_txns (account_id, statement_id, posted, amount_cents, description, row_hash) "
                            "VALUES (?,?,?,?,?,?)", (chk.id, sid, "2026-10-21", -40000, "LOANCO CCPYMT", "lc"))
            st.conn.commit()
            txn = st.conn.execute("SELECT id FROM bank_txns WHERE row_hash='lc'").fetchone()[0]
        section = self.get("/cashflow", month="2026-10")[1].split('id="balances"')[1].split("</section>")[0]
        self.assertIn("LOANCO CCPYMT", section)
        self.assertIn(f'name="txn" value="{txn}"', section)  # a category box for the charge
        self.assertIn('value="/cashflow?open=balances&amp;month=2026-10#balances"', section)
        self.assertIn('name="merchant" value="LOANCO CCPYMT"', section)
        self.post("/merchants/category", {"merchant": "LOANCO CCPYMT", "category": "Loan"})
        html = self.get("/cashflow", month="2026-10")[1]
        self.assertNotIn("LOANCO CCPYMT", html.split('id="balances"')[1].split("</section>")[0])
        self.assertIn('id="cat-loan"', html)  # now it's spending
