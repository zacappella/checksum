"""Reviewing spending-log issues (decisions survive re-syncs) and the Overview home page. Synthetic data only."""
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from checksum.bulk import import_folder
from checksum.store import Store
from tests.fixtures import credit_union_pages, render_pages
from tests.test_web_store import Base

HEADER = "Date,Cost,Merchant,Category,Notes\n"
# Two identical Cafe rows (a duplicate warning), a row with a bad date (an error), and a $40.00 fuel purchase that
# matches the synthetic credit union's "FUEL STATION -40.00" on 03/09.
MARCH = HEADER + "3,4.23,Cafe,Food,\n3,4.23,Cafe,Food,\nxx,9.99,Mystery,Food,\n9,40.00,Fuel,Gas,\n"


class IssuesBase(Base):
    def write(self, text, name="Mar 2026"):
        (self.csv / f"{name}.csv").write_text(text)

    def sync(self):
        return self.post("/sheet/sync", {"force": "1"})

    def issues(self, status="open", **kw):
        html = self.client.get("/sheet/issues", query_string={"status": status, **kw}).get_data(as_text=True)
        return html, re.findall(r'name="fingerprint" value="([0-9a-f]+)"', html)

    def decide(self, fp, decision, **extra):
        return self.post("/sheet/issues/decide", {"fingerprint": fp, "decision": decision, **extra})


class TestIssues(IssuesBase):
    def test_decisions_survive_resyncs_and_inserted_rows(self):
        self.write(MARCH)
        self.sync()
        html, fps = self.issues()
        self.assertEqual(len(fps), 2)  # the error and the duplicate warning
        self.assertIn("To review (2)", html)
        dup = next(fp for fp in fps if fp in html.split("Same date, amount and vendor")[1][:2000])
        r = self.decide(dup, "dismissed", note="two coffees", status="open")
        self.assertEqual(r.status_code, 302)

        html, fps = self.issues()
        self.assertEqual(len(fps), 1)
        html, dismissed = self.issues("dismissed")
        self.assertEqual(dismissed, [dup])
        self.assertIn("two coffees", html)

        # A new row inserted above shifts every row number; the decision still applies after the re-sync.
        self.write(HEADER + "1,2.00,Bakery,Food,\n" + MARCH[len(HEADER):])
        self.sync()
        self.assertEqual(self.issues("dismissed")[1], [dup])
        self.assertEqual(len(self.issues()[1]), 1)
        self.assertIn("row 4", self.issues("dismissed")[0])  # shown at its new position

    def test_needs_fixing_becomes_fixed_when_the_sheet_changes(self):
        self.write(MARCH)
        self.sync()
        html, fps = self.issues()
        err = fps[0]  # errors are listed before warnings
        self.assertLess(html.index(f'id="i-{err}"'), html.index("is not a recognizable date"))
        self.decide(err, "confirmed", note="ask Sam")
        html, flagged = self.issues("confirmed")
        self.assertEqual(flagged, [err])
        self.assertIn("Needs fixing (1)", html)

        self.write(MARCH.replace("xx,9.99", "4,9.99"))  # the date gets fixed in the sheet
        self.sync()
        html, flagged = self.issues("confirmed")
        self.assertEqual(flagged, [])
        self.assertIn("Fixed since you flagged them", html)
        self.assertIn("ask Sam", html)

    def test_undo_and_bad_requests(self):
        self.write(MARCH)
        self.sync()
        fp = self.issues()[1][0]
        self.decide(fp, "dismissed")
        self.assertNotIn(fp, self.issues()[1])
        self.decide(fp, "reopen")
        self.assertIn(fp, self.issues()[1])
        self.assertEqual(self.decide(fp, "maybe").status_code, 400)
        self.assertEqual(self.decide("0" * 24, "dismissed").status_code, 400)  # no such problem
        self.assertEqual(self.decide(fp, "dismissed", csrf_token="x").status_code, 403)
        self.assertEqual(self.client.get("/sheet/issues?status=weird").status_code, 400)

    def test_duplicate_shows_both_rows_and_bank_matches(self):
        pdfs = Path(self.tmp) / "pdfs"
        pdfs.mkdir()
        render_pages(credit_union_pages(), str(pdfs / "cu.pdf"))
        with Store(self.db) as st:
            import_folder(st, pdfs, create_owner="me")
        self.write(MARCH + "9,40.00,Fuel,Gas,\n")  # the fuel row twice: one bank charge for two sheet rows
        self.sync()
        html, _ = self.issues()
        fuel = html[html.index("Same date, amount and vendor as row 5"):]
        self.assertIn("First", fuel)
        self.assertIn("1 transaction(s) of exactly this amount nearby", fuel)
        self.assertIn("Example FCU Checking 0004 &middot; Debit FUEL STATION", fuel)
        self.assertIn("suggests a double entry", fuel)
        cafe = html[html.index("Same date, amount and vendor as row 2"):]
        self.assertIn("No bank transaction of exactly this amount nearby", cafe)


class TestOverview(IssuesBase):
    def home(self):
        return self.client.get("/").get_data(as_text=True)

    def test_fresh_install_shows_getting_started(self):
        html = self.home()
        self.assertIn("Getting started", html)
        self.assertIn('<a href="/import-folder">Import your statements</a>', html)
        self.assertIn("The spending log has never been synced.", html)
        self.assertIn('href="/" aria-current="page">Overview', html)

    def test_attention_items_and_balances(self):
        pdfs = Path(self.tmp) / "pdfs"
        pdfs.mkdir()
        render_pages(credit_union_pages(), str(pdfs / "march.pdf"))
        may = [[ln.replace("03/", "05/").replace("Regular 1 of 2", "Regular 1 of 2") for ln in page]
               for page in credit_union_pages(checking_closing="2,809.75")]
        render_pages(may, str(pdfs / "may.pdf"))  # April is missing: a gap for every account
        with Store(self.db) as st:
            import_folder(st, pdfs, create_owner="me")
            st.create_account("Chase Card", "Chase", "card", "joint")
        self.write(MARCH)
        self.sync()
        html = self.home()
        self.assertNotIn("Getting started", html)
        # March's 2 problem rows: statements already cover March, so they decide and the Overview stays quiet
        self.assertNotIn("spending-log row(s) to review", html)
        with Store(self.db) as st:
            self.assertEqual(st.issue_counts()["open"], 2)  # still listed on the spending log's Issues page
        self.write(MARCH, name="Jun 2026")  # a month the statements don't reach yet: the sheet still matters
        self.sync()
        self.assertIn("2 spending-log row(s) to review.", self.home())
        self.assertIn("Example FCU Checking 0004: no statement covers 2026-03-31 to 2026-05-01", html)
        self.assertIn("No statements imported for Chase Card yet.", html)
        self.assertIn("$2,809.75", html)  # checking's latest closing balance
        self.assertIn("2026-05-31", html)
        self.assertIn('href="/review?month=2026-05"', html)
        self.assertIn("Sync spending log", html)

    def test_balance_handoff_mismatch_and_stale_or_failed_sync(self):
        with Store(self.db) as st:
            a = st.create_account("Checking", "X", "bank", "me")
            for start, end, opening, closing in (("2026-03-01", "2026-03-31", 100, 200), ("2026-04-01", "2026-04-30", 250, 300)):
                st.conn.execute("INSERT INTO statements (account_id, source_sha256, period_start, period_end, opening_cents, "
                                "closing_cents, txn_count, imported_at) VALUES (?,?,?,?,?,?,0,'t')", (a.id, "h", start, end, opening, closing))
            old = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat(timespec="seconds")
            st.conn.execute("INSERT INTO sheet_syncs (source, finished_at, ok, summary) VALUES ('csv', ?, 1, '{}')", (old,))
            st.conn.commit()
        html = self.home()
        self.assertIn("Checking: the 2026-03-31 closing balance ($2.00) doesn&#39;t match the next opening balance ($2.50).", html)
        self.assertIn("The spending log was last synced 10 days ago.", html)
        with Store(self.db) as st:
            st.conn.execute("INSERT INTO sheet_syncs (source, finished_at, ok, summary) VALUES ('csv', ?, 0, '{}')",
                            (datetime.now(timezone.utc).isoformat(timespec="seconds"),))
            st.conn.commit()
        self.assertIn("The last spending-log sync failed.", self.home())

    def test_nothing_to_do(self):
        with Store(self.db) as st:
            st.conn.execute("INSERT INTO sheet_syncs (source, finished_at, ok, summary) VALUES ('csv', ?, 1, '{}')",
                            (datetime.now(timezone.utc).isoformat(timespec="seconds"),))
            st.conn.commit()
        self.assertIn("Nothing needs your attention.", self.home())

    def test_not_found_page_still_renders_the_nav(self):
        r = self.client.get("/nope")
        self.assertEqual(r.status_code, 404)
        self.assertIn("Back to the overview", r.get_data(as_text=True))


if __name__ == "__main__":
    import unittest
    unittest.main()
