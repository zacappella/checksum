"""Range view, year-by-year comparisons and the Trends window. Synthetic data only."""
import unittest
from datetime import date

from checksum.analytics import build
from checksum.store import Store
from checksum.web import charts, group_months, year_compare
from tests.test_analytics import CARD, CARD2, PagesBase, T, months_statements

MONTHS = [(y, m) for y in (2024, 2025, 2026) for m in range(1, 13) if (y, m) <= (2026, 10)]


def three_years(extra=()):
    """Groceries rising each year on one card; a second card that only starts in 2026."""
    bank = [T(CARD, y, m, 5, -(10000 + (y - 2024) * 1000), "GROCER") for y, m in MONTHS]
    bank += [T(CARD2, 2026, m, 9, -5000, "BOOKSHOP") for m in range(1, 11)] + list(extra)
    stmts = months_statements(CARD, months=MONTHS) + months_statements(CARD2, months=[(2026, m) for m in range(1, 11)])
    return build(bank, stmts, merchant_categories={"GROCER": "Groceries", "BOOKSHOP": "Books"})


class TestGrouping(unittest.TestCase):
    def test_group_months(self):
        ms = ["2025-11", "2025-12", "2026-01", "2026-02", "2026-03", "2026-04"]
        self.assertEqual([(p["label"], p.get("covers")) for p in group_months(ms, "year")], [("2025", "Nov-Dec"), ("2026", "Jan-Apr")])
        self.assertEqual([(p["label"], len(p["months"]), p.get("covers")) for p in group_months(ms, "quarter")],
                         [("Q4 '25", 2, "Nov-Dec"), ("Q1 '26", 3, None), ("Q2 '26", 1, "Apr")])
        self.assertEqual([p["label"] for p in group_months(ms[:2], "month")], ["Nov", "Dec"])  # one year: no year needed
        self.assertEqual([p["label"] for p in group_months(ms[1:3], "month")], ["Dec '25", "Jan '26"])

    def test_bars_with_a_gappy_second_line(self):
        svg = charts.bars(["a", "b", "c"], [("x", "s-in", [1, 2, 3])], line=("y", "s-net", [1, 1, 1]),
                          lines=[("avg", "s-avg", [None, 200, 300])])
        self.assertEqual(svg.count('class="line s-avg"'), 1)  # one segment, starting where there's data
        self.assertEqual(svg.count('class="dot s-avg"'), 2)


class TestYearCompare(unittest.TestCase):
    def test_like_for_like_and_accounts_that_joined_later(self):
        a = three_years()
        c = year_compare(a, a.months)
        self.assertEqual(c["years"], ["2024", "2025", "2026"])
        self.assertEqual(c["covers"], {"2024": None, "2025": None, "2026": "Jan-Oct"})
        rows = {r["name"]: r for r in c["rows"]}
        self.assertEqual(rows["Groceries"]["by_year"], [120000, 132000, 120000])
        # 2026 Jan-Oct (10 x 120.00) against 2025 Jan-Oct (10 x 110.00), not all of 2025
        self.assertEqual((rows["Groceries"]["now"], rows["Groceries"]["then"], rows["Groceries"]["pct"]), (120000, 110000, 9))
        self.assertEqual((rows["Books"]["then"], rows["Books"]["pct"]), (0, None))
        self.assertEqual(c["joined"], [("Travel Card", "2026-01")])
        same = year_compare(a, a.months, same_accounts=True)
        self.assertEqual(same["left_out"], ["Travel Card"])
        self.assertNotIn("Books", {r["name"] for r in same["rows"]})
        self.assertIsNone(year_compare(a, [m for m in a.months if m.startswith("2026")]))


class TestPages(PagesBase):
    def test_range_view(self):
        html = self.get("/cashflow", view="range")[1]
        self.assertIn('aria-current="page">Range</a>', html)
        self.assertIn('href="/cashflow?view=range&amp;span=24"', html)
        self.assertIn("Cash flow <span class=\"muted-h\">July 2026 to October 2026</span>", html)  # all 4 months there are
        self.assertIn("By month", html)
        html = self.get("/cashflow", view="range", span="custom", **{"from": "2026-08", "to": "2026-09"})[1]
        self.assertIn("August 2026 to September 2026", html)
        self.assertIn("By year", self.get("/cashflow", view="range", by="year")[1])
        self.assertEqual(self.get("/cashflow", view="range", span="nope")[0], 404)
        self.assertEqual(self.get("/cashflow", view="range", span="custom", **{"from": "1999-01"})[0], 404)

    def test_month_view_shows_last_year(self):
        self.assertIn(">Last year</span>", self.get("/cashflow", month="2026-10")[1])

    def test_trends_window(self):
        html = self.get("/trends", window="all")[1]
        self.assertIn('href="/trends?window=all" aria-current="page"', html)
        self.assertIn("over the last 4 months", html)
        self.assertEqual(self.get("/trends", window="7")[0], 404)


if __name__ == "__main__":
    unittest.main()
