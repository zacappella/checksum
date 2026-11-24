"""Merchant keys: one store's charges are one merchant whatever follows the name, and the schema v9 migration that
moves merchant categories and recurring-charge names to the new keys. Fictional merchants only."""
import sqlite3
import unittest

from checksum.analytics import merchant_key, merchant_key_v1
from checksum.store import MIGRATIONS, Store
from tests.test_analytics import PagesBase


class TestOneStoreOneKey(unittest.TestCase):
    def same(self, key, *descriptions):
        for d in descriptions:
            self.assertEqual(merchant_key(d), key, d)

    def test_town_or_street_after_the_store_number(self):
        # Different cards print the town, a street or nothing after the store number.
        self.same("FUELCO",
                  "Debit FUELCO 147 600100200301 (05/01/2026) PINEVALE NY 99999999",
                  "FUELCO 147 4100 HARBOR HGHY - BRI PINEVALE 10001 NY USA 2%",
                  "FUELCO 821 1200 MAPLE ROAD OAKDALE 10002 NY USA 2%",
                  "POS Purchase Fuelco 821 Oakdale NY",
                  "Debit Card Purchase Fuelco 147 800- 5550100")
        self.assertNotEqual(merchant_key_v1("FUELCO 147 4100 HARBOR HGHY"), merchant_key_v1("POS Purchase Fuelco 821 Oakdale NY"))

    def test_store_codes_hashes_states_and_suffixes(self):
        self.same("BURGER BARN", "POS BURGER BARN F54321 OF NY 000012345600", "Debit BURGER BARN #0123 OAKDALE NY",
                  "BURGER BARN INC #141 OAKDALE NY")
        self.same("PIE PALS", "POS PIE PAL'S M1234 OF NY 000076543200", "Debit Card Purchase Pie Pals 4229")
        self.same("PETPAL", "Debit PETPAL # 0123 600100200302 (05/16/2026) PINEVALE NY", "PETPAL # 0123 10 HILL ROAD PINEVALE")
        self.same("BEANERY", "BEANERY 8005550102 800-555-0102 WA", "Recurring Debit Card Beanery 8005550102")
        self.same("TUNEBOX", "Tunebox USA 877-5550101 NY", "Recurring Debit Card Tunebox P12A34Bc56")
        self.same("GROCER", "Debit GROCER STORE #38 100 MAIN ST", "GROCER 38 100 MAIN ST", "Debit Card Purchase Grocer S Oakdale NY")

    def test_order_ids_and_web_addresses(self):
        self.same("BOOKNOOK", "Booknook*N12N34AB5 Booknook.com/bill NJ", "Booknook*6A1BC0DE2 Booknook.com/bill NJ")
        self.same("SHOPMART.COM", "SHOPMART.COM 8005550103702 SW 8TH ST", "POS Purchase Shopmart.com Pinevale",
                  "POS Purchase Shopmart.Com*Sq1 Pinevale Wa")
        self.same("LEAFY", "Debit LEAFY 600100200304 (01/10/2026) DELIVERIT.COM CA", "Debit Card Purchase Leafy Deliverit.C C",
                  "Debit Card Purchase Leafy By Deliverit")
        self.same("BULKBARN", "Debit BULKBARN *ANNUAL RENEWAL 600100200303")

    def test_names_run_into_numbers_and_repeated_names(self):
        self.same("ROSAS DELICATESSE", "TST*ROSAS DELICATESSE1200 Route 9 Ste 4", "Debit Card Purchase Tst*Rosas Delicatesse")
        self.same("INSURECO", "ACH Withdrawal INSURECO INSURECO PYMT PAT Q PUBLIC", "ACH Withdrawal INSURECO 8555550104")
        self.same("VALLEY CLINIC", "MED*VALLEY CLINIC 9000 FRANKLIN DR #100", "Debit Card Purchase Med*Valley Clinic")
        self.same("HOME HELPERS", "HOME HELPERS- PINEVALE410 Oak Circle", "HOME HELPERS 300 Elm Road #B2")

    def test_different_merchants_stay_apart(self):
        for a, b in (("BROKERCO BUY", "BROKERCO SELL"), ("Transfer to Share 0002", "Transfer from Share 0001"),
                     ("ACH Withdrawal LENDCO LN 005 PYMT", "ACH Withdrawal LENDCO MORTG MTGPMT"),
                     ("TST*OAKDALE INN 120 Oak Rd", "Oakdale Wine & Spirit")):
            self.assertNotEqual(merchant_key(a), merchant_key(b), (a, b))
        self.same("CITY POWER", "ACH Withdrawal CITY POWER & LIGHT 800-555")
        self.same("1ST CLASS", "1ST CLASS MOVING AND S140 WALNUT")

    def test_keys_are_stable(self):
        for d in ("FUELCO 147 4100 HARBOR HGHY", "BURGER BARN #12", "TST*ROSAS DELICATESSE1200 Route 9", "SHOPMART.COM 80"):
            self.assertEqual(merchant_key(merchant_key(d)), merchant_key(d), d)


class TestMigration(PagesBase):
    """A v8 database with categories and names under the old keys, opened by this version."""

    def make_v8(self, txns, categories=(), names=()):
        with Store(self.db) as st:
            acct = st.conn.execute("SELECT id FROM accounts WHERE kind='card'").fetchone()[0]
            sid = st.conn.execute("SELECT id FROM statements WHERE account_id=? ORDER BY period_start DESC", (acct,)).fetchone()[0]
            for i, (desc, cents) in enumerate(txns):
                st.conn.execute("INSERT INTO bank_txns (account_id, statement_id, posted, amount_cents, description, row_hash) "
                                "VALUES (?,?,?,?,?,?)", (acct, sid, f"2026-10-{1 + i % 28:02d}", cents, desc, f"mig{i}"))
            st.conn.execute("DELETE FROM merchant_categories")
            for i, (m, c) in enumerate(categories):
                st.conn.execute("INSERT INTO merchant_categories VALUES (?,?,?)", (m, c, f"2026-01-{1 + i:02d}"))
            for i, (m, anchor, n) in enumerate(names):
                st.conn.execute("INSERT INTO recurring_names (merchant, anchor_cents, name, set_at) VALUES (?,?,?,?)",
                                (m, anchor, n, f"2026-02-{1 + i:02d}"))
            st.conn.execute("DROP TABLE merchant_merges")
            st.conn.commit()
            st.conn.execute("PRAGMA user_version = 8")

    def test_categories_move_to_the_new_key(self):
        town = [f"Debit FUELCO 147 6001002{i:05d} (05/01/2026) PINEVALE NY 99999999" for i in range(5)]
        street = ["FUELCO 147 4100 HARBOR HGHY PINEVALE 10001 NY USA 2%"] * 2
        self.make_v8([(d, -4000) for d in town + street], categories=[("FUELCO PINEVALE", "Car"), ("GROCER", "Groceries"),
                                                                     ("GONE AWAY #7", "Misc")])
        with Store(self.db) as st:
            self.assertEqual(st.schema_version, len(MIGRATIONS))
            cats = st.merchant_categories()
            self.assertEqual((cats.get("FUELCO"), cats.get("GROCER"), cats.get("GONE AWAY")), ("Car", "Groceries", "Misc"))
            self.assertNotIn("FUELCO PINEVALE", cats)
            self.assertEqual(st.merchant_merges(), [])
            a = st.analysis()
        self.assertEqual({t.category for t in a.txns if t.merchant == "FUELCO"}, {"Car"})  # the street ones too

    def test_conflicting_categories_keep_the_more_used_and_are_shown(self):
        town = [f"Debit FUELCO 147 6001002{i:05d} (05/01/2026) PINEVALE NY 99999999" for i in range(5)]
        street = ["FUELCO 147 4100 HARBOR HGHY PINEVALE 10001 NY USA 2%"] * 2
        self.make_v8([(d, -4000) for d in town + street],
                     categories=[("FUELCO PINEVALE", "Car"), ("FUELCO HARBOR", "Snacks")])
        with Store(self.db) as st:
            self.assertEqual(st.merchant_categories()["FUELCO"], "Car")
            (m,) = st.merchant_merges()
            self.assertEqual((m["merchant"], m["kind"], m["kept"], m["dropped"]), ("FUELCO", "category", "Car", "Snacks"))
            self.assertIn("FUELCO PINEVALE (5 charges)", m["detail"])
            self.assertIn("FUELCO HARBOR (2 charges)", m["detail"])
        _, html = self.get("/categories")
        self.assertIn('<h2 id="merged">', html)
        self.assertIn("Use Snacks", html)
        self.assertEqual(self.post("/merchants/merge", {"id": m["id"], "action": "switch"}).status_code, 302)
        with Store(self.db) as st:
            self.assertEqual(st.merchant_categories()["FUELCO"], "Snacks")
            self.assertEqual(st.merchant_merges(), [])
        self.assertNotIn('<h2 id="merged">', self.get("/categories")[1])

    def test_ok_keeps_the_winner_and_setting_a_category_clears_the_note(self):
        self.make_v8([("Debit FUELCO 147 61 PINEVALE NY", -4000)] * 1 + [("FUELCO 147 4100 HARBOR HGHY", -4000)],
                     categories=[("FUELCO PINEVALE", "Car"), ("FUELCO HARBOR", "Snacks")])
        with Store(self.db) as st:
            (m,) = st.merchant_merges()
        self.post("/merchants/merge", {"id": m["id"], "action": "keep"})
        with Store(self.db) as st:
            self.assertEqual(st.merchant_merges(), [])
            self.assertEqual(st.merchant_categories()["FUELCO"], m["kept"])
        self.assertEqual(self.post("/merchants/merge", {"id": m["id"], "action": "keep"}).status_code, 400)

    def test_same_category_under_two_old_keys_is_no_conflict(self):
        self.make_v8([("Debit FUELCO 147 61 PINEVALE NY", -4000), ("FUELCO 147 4100 HARBOR HGHY", -4000)],
                     categories=[("FUELCO PINEVALE", "Car"), ("FUELCO HARBOR", "car ")])
        with Store(self.db) as st:
            self.assertEqual(st.merchant_categories()["FUELCO"], "Car")
            self.assertEqual(st.merchant_merges(), [])

    def test_recurring_names_move_and_still_apply(self):
        loans = [(f"ACH Withdrawal LENDCO 120 AGNT PYMNT {m}", -21500) for m in range(3)]
        self.make_v8(loans, names=[("LENDCO AGNT", 21500, "Solar loan"), ("STREAMLY ZQ12", None, "Streamly")])
        with Store(self.db) as st:
            self.assertEqual(sorted(st.recurring_names()), [("LENDCO", 21500, "Solar loan"), ("STREAMLY", None, "Streamly")])

    def test_two_names_at_one_amount_keep_the_latest_and_are_shown(self):
        self.make_v8([("ACH Withdrawal LENDCO 120 AGNT PYMNT", -21500), ("ACH Withdrawal LENDCO 9 PYMT", -21500)],
                     names=[("LENDCO AGNT", 21500, "Old name"), ("LENDCO PYMT", 21500, "New name")])
        with Store(self.db) as st:
            self.assertEqual(st.recurring_names(), [("LENDCO", 21500, "New name")])
            (m,) = st.merchant_merges()
            self.assertEqual((m["kind"], m["kept"], m["dropped"]), ("name", "New name", "Old name"))
        _, html = self.get("/categories")
        self.assertIn("recurring name", html)
        self.assertNotIn("Use Old name", html)

    def test_a_failed_migration_changes_nothing(self):
        self.make_v8([], categories=[("FUELCO PINEVALE", "Car")])
        step = MIGRATIONS[8]

        def broken(conn):
            step(conn)
            raise sqlite3.OperationalError("disk full")
        MIGRATIONS[8] = broken
        try:
            with self.assertRaises(sqlite3.OperationalError):
                Store(self.db)
        finally:
            MIGRATIONS[8] = step
        c = sqlite3.connect(self.db)
        self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0], 8)
        self.assertEqual(c.execute("SELECT merchant FROM merchant_categories").fetchall(), [("FUELCO PINEVALE",)])
        c.close()


if __name__ == "__main__":
    unittest.main()
