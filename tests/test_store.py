import os
import stat
import tempfile
import unittest
from datetime import date
from pathlib import Path

from checksum.models import AccountKind, ParsedStatement, ParsedTransaction, SheetEntry, SheetProblem
from checksum.store import MIGRATIONS, AlreadyImported, ImportRejected, Store, StoreError


def stmt(start, end, opening, txns, kind=AccountKind.BANK, sha="aa"):
    """txns: [(date, cents, description)]; the closing balance is computed so the statement ties out."""
    total = sum(c for _, c, _ in txns)
    closing = opening + total if kind is AccountKind.BANK else opening - total
    return ParsedStatement("Test Bank", kind, start, end, opening, closing,
                           [ParsedTransaction(d, c, desc, 1, i + 1) for i, (d, c, desc) in enumerate(txns)], [], sha)


JAN = stmt(date(2026, 1, 1), date(2026, 1, 31), 100000,
           [(date(2026, 1, 2), 250000, "PAYROLL"), (date(2026, 1, 3), -8417, "GROCERY"), (date(2026, 1, 3), -8417, "GROCERY")])
FEB = stmt(date(2026, 2, 1), date(2026, 2, 28), JAN.closing_cents, [(date(2026, 2, 5), -12000, "ELECTRIC")], sha="bb")


class Base(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.acct = self.store.create_account("Joint checking", "Test Bank", "bank", "joint")

    def count(self, table):
        return self.store.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


class TestSchemaAndFiles(unittest.TestCase):
    def test_v1_database_upgrades_and_keeps_its_rows(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "old.db"
            c = sqlite3.connect(path)
            c.executescript(MIGRATIONS[0] + "\nPRAGMA user_version = 1;")
            c.execute("INSERT INTO sheet_tabs (tab, year, month, rows_read, entries, errors, warnings, content_hash, "
                      "synced_at) VALUES ('Jan 2026', 2026, 1, 1, 1, 0, 0, 'h', 't')")
            c.execute("INSERT INTO sheet_entries (tab,row_number,entry_date,amount_cents,vendor,raw,row_hash) "
                      "VALUES ('Jan 2026', 2, '2026-01-05', -500, 'Cafe', '[]', 'x')")
            c.commit()
            c.close()
            with Store(path) as s:
                self.assertEqual(s.schema_version, len(MIGRATIONS))
                rows = s.sheet_entries("Jan 2026")
                self.assertEqual((rows[0]["vendor"], rows[0]["day_known"]), ("Cafe", 1))

    def test_migration_is_idempotent_and_newer_db_refused(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "sub" / "x.db"
            Store(path).close()
            s = Store(path)
            self.assertEqual(s.schema_version, len(MIGRATIONS))
            s.conn.execute("PRAGMA user_version = 99")
            s.conn.commit()
            s.close()
            with self.assertRaises(StoreError):
                Store(path)

    @unittest.skipIf(os.name == "nt", "POSIX permissions")
    def test_database_and_directory_are_private(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "private" / "x.db"
            Store(path).close()
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)


class TestAccounts(Base):
    def test_create_find_and_unique_case_insensitive(self):
        self.assertEqual(self.store.find_account("joint CHECKING").id, self.acct.id)
        self.assertEqual(self.store.find_account(str(self.acct.id)).name, "Joint checking")
        with self.assertRaises(StoreError):
            self.store.create_account("JOINT checking", "x", "bank", "me")

    def test_validation(self):
        for kwargs in (dict(name="", kind="bank", owner="me"), dict(name="a" * 61, kind="bank", owner="me"),
                       dict(name="ok", kind="wallet", owner="me"), dict(name="ok", kind="bank", owner="boss"),
                       dict(name="ok", kind="bank", owner="me", last4="12345"),
                       dict(name="ok", kind="bank", owner="me", last4="12ab")):
            with self.assertRaises(StoreError, msg=kwargs):
                self.store.create_account(institution="x", **kwargs)
        self.assertEqual(self.store.create_account("ok", "x", "card", "partner", last4="1234").last4, "1234")


class TestImport(Base):
    def test_happy_path_stores_everything_including_identical_same_day_charges(self):
        r = self.store.import_statement(self.acct.id, JAN)
        self.assertEqual((r.new, r.duplicates, r.warnings), (3, 0, []))
        rows = self.store.transactions(r.statement_id)
        self.assertEqual([x["amount_cents"] for x in rows], [250000, -8417, -8417])
        st = self.store.statement(r.statement_id)
        self.assertEqual((st["opening_cents"], st["closing_cents"], st["txn_count"]), (100000, JAN.closing_cents, 3))

    def test_statement_that_does_not_tie_out_is_refused_and_nothing_is_stored(self):
        bad = stmt(date(2026, 1, 1), date(2026, 1, 31), 100, [(date(2026, 1, 2), 500, "X")])
        bad.closing_cents += 1
        with self.assertRaises(ImportRejected):
            self.store.import_statement(self.acct.id, bad)
        self.assertEqual(self.store.statements(self.acct.id), [])

    def test_account_kind_must_match(self):
        card = stmt(date(2026, 1, 1), date(2026, 1, 31), 0, [(date(2026, 1, 2), -500, "X")], kind=AccountKind.CARD)
        with self.assertRaises(ImportRejected):
            self.store.import_statement(self.acct.id, card)
        with self.assertRaises(StoreError):
            self.store.import_statement(999, JAN)

    def test_reimport_refused_unless_replace(self):
        first = self.store.import_statement(self.acct.id, JAN)
        with self.assertRaises(AlreadyImported) as cm:
            self.store.import_statement(self.acct.id, JAN)
        self.assertEqual(cm.exception.statement_id, first.statement_id)
        again = self.store.import_statement(self.acct.id, JAN, replace=True)
        self.assertEqual((again.new, len(self.store.statements(self.acct.id))), (3, 1))
        self.assertEqual(self.count("bank_txns"), 3)

    def test_failure_midway_rolls_back_completely(self):
        class FlakyDate(date):
            """isoformat() works while hashing, then fails on the 2nd row's INSERT (inside the transaction)."""
            calls = 0

            def isoformat(self):
                FlakyDate.calls += 1
                if FlakyDate.calls == 4:
                    raise RuntimeError("disk on fire")
                return super().isoformat()

        broken = stmt(date(2026, 1, 1), date(2026, 1, 31), 0,
                      [(FlakyDate(2026, 1, 2), 100, "ok"), (FlakyDate(2026, 1, 3), 200, "x")])
        with self.assertRaises(RuntimeError):
            self.store.import_statement(self.acct.id, broken)
        self.assertEqual(FlakyDate.calls, 4)  # the failure really happened after the first row was written
        self.assertEqual(self.store.statements(self.acct.id), [])
        self.assertEqual(self.count("bank_txns"), 0)
        self.assertEqual(self.store.import_statement(self.acct.id, JAN).new, 3)  # store still usable

    def test_overlapping_statements_do_not_duplicate_transactions(self):
        first = stmt(date(2026, 1, 1), date(2026, 1, 31), 1000, [(date(2026, 1, 25), -500, "SHARED")])
        second = stmt(date(2026, 1, 20), date(2026, 2, 19), 1000,
                      [(date(2026, 1, 25), -500, "SHARED"), (date(2026, 2, 1), -300, "NEW")], sha="cc")
        self.store.import_statement(self.acct.id, first)
        r = self.store.import_statement(self.acct.id, second)
        self.assertEqual((r.new, r.duplicates), (1, 1))
        self.assertTrue(any("Overlaps" in w for w in r.warnings), r.warnings)
        self.assertTrue(any("already imported" in w for w in r.warnings), r.warnings)
        self.assertEqual(self.count("bank_txns"), 2)

    def test_delete_cascades(self):
        r = self.store.import_statement(self.acct.id, JAN)
        self.assertTrue(self.store.delete_statement(r.statement_id))
        self.assertEqual(self.count("bank_txns"), 0)
        self.assertFalse(self.store.delete_statement(r.statement_id))

    def test_account_stats(self):
        self.store.import_statement(self.acct.id, JAN)
        self.store.import_statement(self.acct.id, FEB)
        st = self.store.account_stats()[self.acct.id]
        self.assertEqual((st["statements"], st["txns"], st["first"], st["last"]), (2, 4, "2026-01-01", "2026-02-28"))


class TestContinuity(Base):
    def test_consecutive_matching_statements_have_no_warnings(self):
        self.store.import_statement(self.acct.id, JAN)
        self.assertEqual(self.store.import_statement(self.acct.id, FEB).warnings, [])

    def test_balance_handoff_mismatch(self):
        self.store.import_statement(self.acct.id, JAN)
        off = stmt(date(2026, 2, 1), date(2026, 2, 28), JAN.closing_cents + 5000, [(date(2026, 2, 5), -100, "X")], sha="dd")
        w = self.store.import_statement(self.acct.id, off).warnings
        self.assertTrue(any("previous statement's closing" in x for x in w), w)

    def test_gap_means_missing_statement(self):
        self.store.import_statement(self.acct.id, JAN)
        mar = stmt(date(2026, 3, 1), date(2026, 3, 31), FEB.closing_cents, [(date(2026, 3, 5), -100, "X")], sha="ee")
        w = self.store.import_statement(self.acct.id, mar).warnings
        self.assertTrue(any("may be missing" in x for x in w), w)

    def test_gap_with_unchanged_balance_is_not_a_missing_statement(self):
        self.store.import_statement(self.acct.id, JAN)
        quiet = stmt(date(2026, 3, 1), date(2026, 3, 31), JAN.closing_cents, [(date(2026, 3, 5), -100, "X")], sha="gg")
        self.assertEqual(self.store.import_statement(self.acct.id, quiet).warnings, [])  # February: no activity
        self.assertEqual(self.store.continuity_problems(), [])

    def test_importing_out_of_order_checks_the_next_statement(self):
        self.store.import_statement(self.acct.id, FEB)
        self.assertEqual(self.store.import_statement(self.acct.id, JAN).warnings, [])
        self.store.delete_statement(self.store.statements(self.acct.id)[-1]["id"])  # remove JAN again
        wrong = stmt(date(2026, 1, 1), date(2026, 1, 31), 0, [(date(2026, 1, 2), 100, "X")], sha="ff")
        w = self.store.import_statement(self.acct.id, wrong).warnings
        self.assertTrue(any("next statement's opening" in x for x in w), w)


class TestCoveredUntil(Base):
    def test_every_regularly_used_account_must_be_covered(self):
        self.assertIsNone(self.store.statements_cover_until())
        self.store.import_statement(self.acct.id, JAN)
        self.store.import_statement(self.acct.id, FEB)
        self.assertEqual(self.store.statements_cover_until(), date(2026, 2, 28))
        # A partner's account whose statement runs further doesn't count as covering the others.
        other = self.store.create_account("Partner checking", "Test Bank", "bank", "partner", "0002")
        self.store.import_statement(other.id, stmt(date(2026, 2, 10), date(2026, 3, 9), 50000,
                                                   [(date(2026, 2, 12), -9000, "MARKET")], sha="pc"))
        self.assertEqual(self.store.statements_cover_until(), date(2026, 2, 28))
        # A rarely used card (under $50 a month going out) behind the others doesn't hold them back.
        card = self.store.create_account("Spare card", "Test Bank", "card", "me")
        self.store.import_statement(card.id, stmt(date(2025, 11, 17), date(2026, 1, 16), 0,
                                                  [(date(2025, 12, 1), -900, "SNACK")], kind=AccountKind.CARD, sha="sc"))
        self.assertEqual(self.store.statements_cover_until(), date(2026, 2, 28))

    def test_only_quiet_accounts_fall_back_to_the_latest(self):
        quiet = stmt(date(2026, 1, 1), date(2026, 1, 31), 100000, [(date(2026, 1, 2), 500, "INTEREST")], sha="q")
        self.store.import_statement(self.acct.id, quiet)
        self.assertEqual(self.store.statements_cover_until(), date(2026, 1, 31))


class TestSheetTables(Base):
    def entry(self, row, vendor="V", cents=-100):
        return SheetEntry(row, date(2026, 1, 5), cents, vendor, "Food", None, ("5", "1.00"), f"h{row}")

    def test_replace_tab_is_wholesale_with_counts_and_cascade(self):
        e = [self.entry(2), self.entry(3)]
        p = [SheetProblem(4, "error", "missing amount", ("x",)), SheetProblem(5, "warning", "no vendor")]
        self.store.replace_sheet_tab("Jan 2026", 2026, 1, 6, e, p, "hash1")
        t = self.store.sheet_tab("Jan 2026")
        self.assertEqual((t["entries"], t["errors"], t["warnings"], t["rows_read"]), (2, 1, 1, 6))
        self.assertEqual(self.store.tab_content_hash("Jan 2026"), "hash1")
        self.store.replace_sheet_tab("Jan 2026", 2026, 1, 3, [self.entry(2, "NEW")], [], "hash2")
        self.assertEqual([r["vendor"] for r in self.store.sheet_entries("Jan 2026")], ["NEW"])
        self.assertEqual(self.store.sheet_problems("Jan 2026"), [])
        self.assertEqual(len(self.store.sheet_tabs()), 1)

    def test_sync_log(self):
        self.assertIsNone(self.store.last_sync())
        self.store.record_sync("csv:/x", True, {"entries": 3})
        self.assertEqual(self.store.last_sync()["ok"], 1)


if __name__ == "__main__":
    unittest.main()
