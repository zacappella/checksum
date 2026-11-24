"""Category normalization, merges, description rules, per-transaction categories and the Categories page.
Synthetic data only."""
import unittest
from collections import Counter
from datetime import date

from checksum.analytics import build
from checksum.categories import KEEP, Categorizer, label_key, not_spending
from checksum.reconcile import BankRow, Rules, SheetRow
from checksum.store import MIGRATIONS, Store, StoreError
from tests.test_analytics import CARD, CHECKING, PagesBase, T, months_statements


class TestLabels(unittest.TestCase):
    def test_label_key(self):
        for a, b in [("Health & Beauty", "health and beauties"), ("Groceries", "grocery"), (" Pet  Care ", "pet care"),
                     ("Subscriptions", "subscription"), ("Home-Maint.", "home maint")]:
            self.assertEqual(label_key(a), label_key(b), (a, b))
        self.assertNotEqual(label_key("Gas"), label_key("Glass"))
        self.assertEqual(label_key("Bus"), "bus")  # not "bu"

    def test_most_used_spelling_wins(self):
        cz = Categorizer(Counter({"Groceries": 9, "groceries ": 2, "Grocery": 1}))
        self.assertEqual({cz.canonical(x) for x in ("groceries", "GROCERY", "Groceries")}, {"Groceries"})
        self.assertEqual(cz.canonical(""), "Uncategorized")
        self.assertEqual(cz.canonical("not  spending"), "Not spending")
        self.assertEqual(cz.canonical("Brand new"), "Brand new")

    def test_merges_follow_chains_and_keep(self):
        cz = Categorizer(Counter({"Health": 5, "Health Care": 2, "Doctor": 1, "Golf": 1}),
                         {label_key("Doctor"): "Health Care", label_key("Health Care"): "Health", label_key("Golf"): KEEP})
        self.assertEqual(cz.canonical("doctor"), "Health")
        self.assertEqual(cz.canonical("Golf"), "Golf")
        self.assertEqual(cz.categories(), ["Golf", "Health"])
        loop = Categorizer(Counter({"A": 1, "B": 1}), {"a": "B", "b": "A"})
        self.assertIn(loop.canonical("A"), ("A", "B"))  # a merge loop doesn't hang

    def test_not_spending(self):
        self.assertTrue(all(not_spending(x) for x in ("Savings", "transfers", "Savings Transfer", "Not spending")))
        self.assertFalse(not_spending("Groceries"))


class TestRules(unittest.TestCase):
    def test_rules_land_on_your_categories(self):
        cz = Categorizer(Counter({"Food": 20, "Restaurants": 3, "Pet Care": 4, "Home Maint": 6}))
        self.assertEqual(cz.from_rules("TST*CORNER PIZZA 1200"), "Food")  # your most-used matching name
        self.assertEqual(cz.from_rules("PETSMART #1"), "Pet Care")
        self.assertEqual(cz.from_rules("THE HOME DEPOT 0042"), "Home Maint")
        self.assertEqual(cz.from_rules("SUNOCO 0412"), "Gas")  # no gas category of yours: the generic name
        self.assertEqual(cz.from_rules("ACME CARD CCPYMT"), "Not spending")
        self.assertIsNone(cz.from_rules("MYSTERY SHOP"))
        self.assertIsNone(cz.from_rules("SHELLFISH SHACK DINER"[:9]))  # "SHELLFISH": not the gas station

    def test_config_rules_first(self):
        cz = Categorizer(Counter({"Pet Care": 2}), extra_rules=(("pet care", r"kibble barn"), ("Dining", r"pizza")))
        self.assertEqual(cz.from_rules("KIBBLE BARN 7"), "Pet Care")
        self.assertEqual(cz.from_rules("PIZZA PLACE"), "Dining")

    def test_suggestions(self):
        cz = Categorizer(Counter({"Health": 40, "Health Care": 2, "Groceries": 60, "Grocceries": 1, "Splurge": 1,
                                  "Savings Transfer": 1, "Savings": 6, "Golf": 1}),
                         {label_key("Golf"): KEEP})
        got = {s["label"]: (s["target"], s["why"]) for s in cz.suggestions()}
        self.assertEqual(got["Health Care"], ("Health", '"Health Care" contains "Health"'))
        self.assertEqual(got["Grocceries"], ("Groceries", "looks like a misspelling"))
        self.assertEqual(got["Splurge"], (None, "used only once"))
        self.assertNotIn("Golf", got)  # kept
        self.assertNotIn("Savings Transfer", got)  # not spending either way: merging changes nothing
        self.assertNotIn("Health", got)
        cz = Categorizer(Counter({"Splurge": 1}), chosen=frozenset({"splurge"}))
        self.assertEqual(cz.suggestions(), [])  # a category you typed yourself isn't a stray label


def bank_rows(bank):
    return [BankRow(f"x|{b['id']}", b["id"], b["account_id"], b["account"], b["posted"], b["amount_cents"],
                    b["description"]) for b in bank]


class TestModel(unittest.TestCase):
    def test_priority_and_normalization(self):
        bank = [dict(T(CARD, 2026, 9, 3, -4500, "GREENGROCER #12"), row_hash="a"),
                dict(T(CARD, 2026, 9, 4, -2000, "GREENGROCER #12"), row_hash="b"),
                dict(T(CARD, 2026, 9, 5, -1200, "CORNER PIZZA"), row_hash="c"),
                dict(T(CARD, 2026, 9, 6, -800000, "OUTGOING WIRE 42"), row_hash="d"),
                dict(T(CARD, 2026, 9, 7, -3000, "CORNER PIZZA"), row_hash="e"),
                dict(T(CHECKING, 2026, 9, 8, 15000, "ACME CARD CCPYMT REFUND"), row_hash="f"),
                dict(T(CHECKING, 2026, 9, 9, 2500, "PIZZA PALACE CASHBACK"), row_hash="g")]
        sheet = [SheetRow("t|1", "Sep", 2026, 9, 2, date(2026, 9, 3), True, -4500, "Greengrocer", "groceries "),
                 SheetRow("t|2", "Sep", 2026, 9, 3, date(2026, 9, 7), True, -3000, "Corner Pizza", "Dining out")]
        cz = Categorizer(Counter({"Groceries": 5, "groceries ": 1, "Food": 8, "Dining out": 1}),
                         {label_key("Dining out"): "Food"})
        a = build(bank, months_statements(CARD, CHECKING, months=((2026, 9),)), sheet, bank_rows(bank), [(2026, 9)],
                  categorizer=cz, txn_categories={(CARD[0], "d"): "House purchase"})
        got = {t.row_hash: (t.category, t.category_source, t.flow) for t in a.txns}
        self.assertEqual(got["a"], ("Groceries", "sheet", "spending"))  # "groceries " normalized
        self.assertEqual(got["b"], ("Groceries", "learned", "spending"))
        self.assertEqual(got["e"], ("Food", "sheet", "spending"))  # merged label
        self.assertEqual(got["c"], ("Food", "learned", "spending"))
        self.assertEqual(got["d"], ("House purchase", "txn", "spending"))
        self.assertEqual(got["f"][2], "excluded")  # money in, and a rule says it's a card payment
        self.assertEqual(got["g"], ("Income", "none", "income"))  # money in stays income, even when a rule matches
        self.assertEqual(a.flows["2026-09"].by_category, {"Groceries": 6500, "Food": 4200, "House purchase": 800000})

    def test_learned_categories_keep_to_their_direction(self):
        bank = [dict(T(CHECKING, 2026, 9, 3, -5000, "PAYAPP SENT"), row_hash="a"),
                dict(T(CHECKING, 2026, 9, 10, -2500, "PAYAPP SENT"), row_hash="b"),
                dict(T(CHECKING, 2026, 9, 12, 4000, "PAYAPP SENT"), row_hash="c")]
        sheet = [SheetRow("t|1", "Sep", 2026, 9, 2, date(2026, 9, 3), True, -5000, "Golf club", "Golf")]
        a = build(bank, months_statements(CHECKING, months=((2026, 9),)), sheet, bank_rows(bank), [(2026, 9)])
        got = {t.row_hash: (t.category, t.category_source) for t in a.txns}
        self.assertEqual(got["b"], ("Golf", "learned"))  # money out learns from money out
        self.assertEqual(got["c"], ("Income", "none"))  # a deposit from the same app isn't Golf income

    def test_rules_fill_statement_only_charges_and_refunds(self):
        bank = [T(CARD, 2026, 9, 3, -2500, "SUNOCO 0412"), T(CARD, 2026, 9, 4, 1000, "TST*NOODLE BAR RETURN"),
                T(CARD, 2026, 9, 5, -900, "MYSTERY SHOP")]
        a = build(bank, months_statements(CARD, months=((2026, 9),)), categorizer=Categorizer(Counter({"Dining": 3})))
        self.assertEqual({t.description: (t.category, t.category_source) for t in a.txns},
                         {"SUNOCO 0412": ("Gas", "rule"), "TST*NOODLE BAR RETURN": ("Dining", "rule"),
                          "MYSTERY SHOP": ("Uncategorized", "none")})
        self.assertEqual(a.flows["2026-09"].coverage, 1500 / 2400)

    def test_merchant_category_beats_rules(self):
        bank = [T(CARD, 2026, 9, 3, -2500, "SUNOCO 0412")]
        a = build(bank, months_statements(CARD, months=((2026, 9),)), merchant_categories={"SUNOCO": "car stuff"},
                  categorizer=Categorizer(Counter({"Car Stuff": 4})))
        self.assertEqual((a.txns[0].category, a.txns[0].category_source), ("Car Stuff", "yours"))

    def test_provisional_months_are_normalized(self):
        bank = [T(CARD, 2026, 10, 5, -20000, "GROCER")]
        sheet = [SheetRow("n|1", "Nov", 2026, 11, 2, date(2026, 11, 3), True, -4000, "Grocer", "groceries"),
                 SheetRow("n|2", "Nov", 2026, 11, 3, date(2026, 11, 4), True, -1000, "Grocer", "Grocery"),
                 SheetRow("n|3", "Nov", 2026, 11, 4, date(2026, 11, 5), True, -9000, "Savings", "Savings transfer")]
        a = build(bank, months_statements(CARD, months=((2026, 10),)), sheet, [], [(2026, 11)],
                  covered_until=date(2026, 10, 31), categorizer=Categorizer(Counter({"Groceries": 7})))
        self.assertEqual(a.flows["2026-11"].by_category, {"Groceries": 5000})

    def test_config_rules_reach_the_store(self):
        from checksum.config import _category_rules, ConfigError
        self.assertEqual(_category_rules({"rules": {"Pet Care": "kibble"}}), (("Pet Care", "kibble"),))
        for bad in ({"rules": {"X": "("}}, {"rules": ["x"]}, {"other": 1}, {"rules": {"X": 3}}):
            with self.assertRaises(ConfigError):
                _category_rules(bad)
        self.assertEqual(Rules(category_rules=(("A", "b"),)).category_rules, (("A", "b"),))


class TestStoreAndPage(PagesBase):
    def test_schema(self):
        with Store(self.db) as st:
            self.assertEqual(st.schema_version, len(MIGRATIONS))

    def test_merges_and_txn_categories(self):
        with Store(self.db) as st:
            st.set_category_merge("Grocceries", "Groceries")
            st.set_category_merge("golf", None, keep=True)
            self.assertEqual({(m["label"], m["target"]) for m in st.category_merges()},
                             {("Grocceries", "Groceries"), ("golf", None)})
            self.assertEqual(st.categorizer().canonical("grocceries"), "Groceries")
            with self.assertRaises(StoreError):
                st.set_category_merge("Groceries", "groceries")  # already the same
            st.set_category_merge("Grocceries", None)
            self.assertEqual([m["label"] for m in st.category_merges()], ["golf"])
            txn = st.conn.execute("SELECT id FROM bank_txns WHERE description='MYSTERY SHOP' LIMIT 1").fetchone()["id"]
            st.set_txn_category(txn, "Gifts")
            a = st.analysis()
            self.assertEqual([t.category for t in a.txns if t.id == txn], ["Gifts"])
            self.assertIn("Gifts", st.categorizer().categories())
            st.set_txn_category(txn, "")
            self.assertEqual(st.txn_categories(), {})
            with self.assertRaises(StoreError):
                st.set_txn_category(999999, "X")

    def test_page_and_forms(self):
        code, html = self.get("/categories")
        self.assertEqual(code, 200)
        self.assertIn("Uncategorized spending", html)
        self.assertIn("MYSTERY SHOP", html)
        self.assertIn('href="/categories"', html)  # in the navigation
        with Store(self.db) as st:
            txn = st.conn.execute("SELECT id FROM bank_txns WHERE description='MYSTERY SHOP' LIMIT 1").fetchone()["id"]
        r = self.post("/transactions/category", {"txn": str(txn), "category": "Hobbies", "next": "/categories#uncategorized"})
        self.assertEqual((r.status_code, r.headers["Location"]), (302, "/categories#uncategorized"))
        html = self.get("/categories")[1]
        self.assertIn("Categories you set on single charges", html)
        self.assertIn("<strong>Hobbies</strong>", html)
        self.assertEqual(self.post("/categories/merge", {"label": "Hobbies", "target": "Groceries", "action": "merge"}).status_code, 302)
        with Store(self.db) as st:
            self.assertEqual([t.category for t in st.analysis().txns if t.id == txn], ["Groceries"])
        self.assertIn("merged into <strong>Groceries</strong>", self.get("/categories")[1])
        self.assertEqual(self.post("/categories/merge", {"label": "Hobbies", "action": "undo"}).status_code, 302)
        self.assertEqual(self.post("/categories/merge", {"label": "Hobbies", "action": "merge"}).status_code, 400)
        self.assertEqual(self.post("/categories/merge", {"label": "Hobbies", "action": "nope"}).status_code, 400)
        self.assertEqual(self.post("/transactions/category", {"txn": "x", "category": "A"}).status_code, 400)
        self.assertEqual(self.post("/categories/merge", {"label": "Hobbies", "action": "keep"}, csrf="bad").status_code, 403)

    def test_merchant_button_from_categories(self):
        r = self.post("/merchants/category", {"merchant": "MYSTERY SHOP", "category": "Hobbies", "next": "/categories"})
        self.assertEqual(r.headers["Location"], "/categories")
        self.assertNotIn('<td>MYSTERY SHOP</td>', self.get("/categories")[1].split("Your categories")[0])


if __name__ == "__main__":
    unittest.main()
