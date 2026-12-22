"""Apple Cash: transfers that arrive less an instant-transfer fee, the other side of a labelled one, and no guessing."""
import unittest
from datetime import date

from checksum.analytics import balance_check, build, other_sides
from checksum.reconcile import BankRow, SheetRow, is_instant_fee
from checksum.store import Store
from tests.test_analytics import CARD, CHECKING, PagesBase, T, months_statements

SPOUSE = (5, "Partner Checking", "bank")
SENT, CASHED = "Debit Card Purchase Apple Cash Sent", "Visa Money Transfer Apple Cash Inst Xfer"


def analyse(bank, sheet=None, own=None, **kw):
    for b in bank:
        b["row_hash"] = str(b["id"])
    rows = [BankRow(f"{b['account_id']}|{b['id']}", b["id"], b["account_id"], b["account"], b["posted"], b["amount_cents"],
                    b["description"]) for b in bank]
    own = {(b["account_id"], b["row_hash"]): c for b, c in own or []}
    return build(bank, months_statements(CHECKING, SPOUSE), sheet, rows, [(2026, 9)] if sheet else None,
                 txn_categories=own, **kw)


class TestInstantFee(unittest.TestCase):
    def test_amounts(self):
        for sent, fee, ok in ((40000, 680, True), (40000, 600, True), (1000, 25, True), (300000, 2500, True),
                              (300000, 1500, True), (40000, 0, False), (40000, 900, False), (40000, -680, False)):
            self.assertEqual(is_instant_fee(sent, fee), ok, (sent, fee))

    def test_set_aside_and_only_the_fee_is_spending(self):
        # The deposit can post before the money is seen leaving the other account.
        a = analyse([T(SPOUSE, 2026, 9, 10, 39320, CASHED), T(CHECKING, 2026, 9, 11, -40000, SENT)])
        f = a.flows["2026-09"]
        self.assertEqual((f.income, f.spending, f.by_category, f.coverage), (0, 680, {"Fees": 680}, 1.0))
        self.assertEqual([t.excluded_why for t in a.txns],
                         ["transfer from Checking, less the $6.80 instant-transfer fee", "transfer to Partner Checking"])
        c = balance_check(a, ["2026-09"])
        self.assertEqual((c.saved, c.in_transit, c.outside, c.total), (-680, 0, 0, -680))

    def test_across_a_month_edge_the_balances_still_add_up(self):
        a = analyse([T(CHECKING, 2026, 9, 30, -40000, SENT), T(SPOUSE, 2026, 10, 1, 39320, CASHED)])
        self.assertEqual([a.flows[m].spending for m in ("2026-09", "2026-10")], [0, 680])
        for m in ("2026-09", "2026-10"):
            c = balance_check(a, [m])
            self.assertEqual(c.saved + c.interest + c.outside + c.in_transit, c.total)

    def test_your_transfer_labels_dont_hide_the_fee(self):
        bank = [T(CHECKING, 2026, 9, 10, -40000, SENT), T(SPOUSE, 2026, 9, 10, 39320, CASHED)]
        a = analyse(bank, own=[(b, "Transfer") for b in bank])
        self.assertEqual((a.flows["2026-09"].income, a.flows["2026-09"].by_category), (0, {"Fees": 680}))

    def test_what_doesnt_match(self):
        for bank in ([T(CHECKING, 2026, 9, 10, -40000, SENT), T(SPOUSE, 2026, 9, 15, 39320, CASHED)],  # 5 days
                     [T(CHECKING, 2026, 9, 10, -40000, SENT), T(CHECKING, 2026, 9, 10, 39320, CASHED)],  # one account
                     [T(CHECKING, 2026, 9, 10, -40000, SENT), T(SPOUSE, 2026, 9, 10, 35000, CASHED)],  # not the fee
                     [T(CHECKING, 2026, 9, 10, -40000, "RENT CO"), T(SPOUSE, 2026, 9, 10, 39320, "PAYROLL ACME")]):
            f = analyse(bank).flows["2026-09"]
            self.assertEqual((f.income, f.spending), (bank[1]["amount_cents"], 40000))

    def test_an_exact_pair_comes_first(self):
        a = analyse([T(CHECKING, 2026, 9, 10, -40000, SENT), T(SPOUSE, 2026, 9, 10, 39320, CASHED),
                     T(SPOUSE, 2026, 9, 12, 40000, CASHED)])
        self.assertEqual((a.flows["2026-09"].income, a.flows["2026-09"].spending), (39320, 0))


class TestNoGuessing(unittest.TestCase):
    def test_a_logged_payment_keeps_its_category_and_the_next_isnt_guessed(self):
        bank = [T(CHECKING, 2026, 9, 3, -4500, SENT), T(CHECKING, 2026, 10, 8, -9000, SENT),
                T(CARD, 2026, 9, 4, -2000, "BOOK NOOK"), T(CARD, 2026, 10, 4, -2100, "BOOK NOOK")]
        sheet = [SheetRow("t|1", "Sep", 2026, 9, 2, date(2026, 9, 3), True, -4500, "Apple Cash", "Bowling"),
                 SheetRow("t|2", "Sep", 2026, 9, 3, date(2026, 9, 4), True, -2000, "Book Nook", "Books")]
        got = [(t.category, t.category_source) for t in analyse(bank, sheet).txns]
        self.assertEqual(got, [("Bowling", "sheet"), ("Uncategorized", "none"), ("Books", "sheet"), ("Books", "learned")])

    def test_a_category_you_set_for_the_merchant_still_applies(self):
        a = analyse([T(CHECKING, 2026, 9, 3, -4500, SENT)])
        a = analyse([T(CHECKING, 2026, 9, 3, -4500, SENT)], merchant_categories={a.txns[0].merchant: "Gifts"})
        self.assertEqual((a.txns[0].category, a.txns[0].category_source), ("Gifts", "yours"))


class TestOtherSide(unittest.TestCase):
    def setUp(self):
        self.bank = [T(CHECKING, 2026, 9, 10, -99000, SENT), T(SPOUSE, 2026, 9, 11, 100000, CASHED)]

    def test_suggested_only_after_a_label_and_nothing_changes_by_itself(self):
        self.assertEqual(other_sides(analyse(self.bank)), [])
        a = analyse(self.bank, own=[(self.bank[0], "Transfer")])
        self.assertEqual([(t.id, o.id) for t, o in other_sides(a)], [(self.bank[0]["id"], self.bank[1]["id"])])
        self.assertEqual(a.flows["2026-09"].income, 100000)
        done = analyse(self.bank, own=[(b, "Transfer") for b in self.bank])
        self.assertEqual((other_sides(done), done.flows["2026-09"].income), ([], 0))

    def test_your_own_category_on_the_other_line_settles_it(self):
        self.assertEqual(other_sides(analyse(self.bank, own=[(self.bank[0], "Transfer"), (self.bank[1], "Gifts")])), [])

    def test_too_different_or_a_real_payment(self):
        far = [self.bank[0], T(SPOUSE, 2026, 9, 11, 120000, CASHED)]
        self.assertEqual(other_sides(analyse(far, own=[(far[0], "Transfer")])), [])
        self.assertEqual(other_sides(analyse(self.bank, own=[(self.bank[0], "Bowling")])), [])


class TestApplePages(PagesBase):
    def add(self, *rows):
        ids = []
        with Store(self.db) as st:
            other = st.create_account("Partner Checking", "Bank", "bank", "partner").id
            chk = st.find_account("Checking").id
            sid = st.conn.execute("SELECT id FROM statements WHERE account_id=? AND period_start='2026-10-01'", (chk,)).fetchone()["id"]
            for mine, posted, cents, desc in rows:
                ids.append(st.conn.execute(
                    "INSERT INTO bank_txns (account_id, statement_id, posted, amount_cents, description, row_hash) VALUES (?,?,?,?,?,?)",
                    (chk if mine else other, sid, posted, cents, desc, f"{posted}{cents}")).lastrowid)
            st.conn.commit()
        return ids

    def test_label_one_side_then_the_other(self):
        sent, got = self.add((True, "2026-10-08", -99000, SENT), (False, "2026-10-09", 100000, CASHED))
        self.assertNotIn('id="transfers"', self.get("/categories")[1])
        r = self.post("/transactions/category", {"txn": str(sent), "category": "Transfer", "next": "/cashflow"})
        self.assertEqual(r.headers["Location"], "/categories#transfers")
        html = self.get("/categories")[1].split('id="transfers"')[1].split("</table>")[0]
        self.assertIn("+$1,000.00", html)
        self.assertIn("other side of -$990.00 on 2026-10-08, Checking", html)
        self.assertIn("other side of a transfer you labelled", self.get("/")[1])
        r = self.post("/transactions/category", {"txn": str(got), "category": "Transfer"})
        self.assertEqual(r.headers["Location"], "/categories")
        self.assertNotIn('id="transfers"', self.get("/categories")[1])

    def test_the_fee_is_listed_under_fees(self):
        self.add((True, "2026-10-08", -40000, SENT), (False, "2026-10-08", 39320, CASHED))
        html = self.get("/cashflow", month="2026-10")[1]
        fees = html.split('id="cat-fees"')[1].split("</details>")[0]
        self.assertIn("Instant-transfer fee", fees)
        self.assertIn("-$6.80", fees)
        self.assertNotIn("+$393.20", html)


if __name__ == "__main__":
    unittest.main()
