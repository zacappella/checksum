"""Buckets of categories, their colors on Cash flow, and the clickable tiles. Synthetic data only."""
import unittest

from checksum.store import Store, StoreError
from tests.test_analytics import PagesBase


class TestStore(PagesBase):
    def test_buckets(self):
        with Store(self.db) as st:
            names = [(b["name"], b["color"]) for b in st.buckets()]
            self.assertEqual(names, [("Essential", "blue"), ("Non-essential", "amber")])
            st.add_bucket("Goals", "teal")
            with self.assertRaises(StoreError):
                st.add_bucket("goals", "rose")  # names are unique, any case
            with self.assertRaises(StoreError):
                st.add_bucket("Other", "plaid")
            goals = st.buckets()[-1]["id"]
            st.set_category_bucket("groceries ", goals)  # any spelling of the category
            self.assertEqual(st.category_buckets(), {"grocery": goals})
            st.update_bucket(goals, name="Saving up", color="violet")
            self.assertEqual((st.buckets()[-1]["name"], st.buckets()[-1]["color"]), ("Saving up", "violet"))
            st.delete_bucket(goals)
            self.assertEqual(st.category_buckets(), {})  # its categories have no bucket now
            with self.assertRaises(StoreError):
                st.set_category_bucket("Groceries", 9999)


class TestPages(PagesBase):
    def test_categories_page_assigns_buckets(self):
        html = self.get("/categories")[1]
        self.assertIn('id="buckets"', html)
        self.assertIn("<strong>Essential</strong>", html)
        row = html.split('name="b:Groceries"')[1].split("</td>")[0]
        self.assertNotIn("selected", row)  # no bucket until you choose one
        self.assertNotIn("uggest", html.split('id="buckets"')[1].split("Labels to review")[0])
        with Store(self.db) as st:
            ess = st.buckets()[0]["id"]
        r = self.post("/categories/buckets", {"b:Groceries": str(ess), "b:Utilities": ""})
        self.assertEqual(r.headers["Location"], "/categories#buckets")
        with Store(self.db) as st:
            self.assertEqual(st.category_buckets(), {"grocery": ess})
        row = self.get("/categories")[1].split('name="b:Groceries"')[1].split("</td>")[0]
        self.assertIn('selected>Essential</option>', row)
        self.assertEqual(self.post("/buckets/add", {"name": "Goals", "color": "teal"}).status_code, 302)
        self.assertIn("<strong>Goals</strong>", self.get("/categories")[1])
        self.assertEqual(self.post("/buckets/add", {"name": "", "color": "teal"}).status_code, 400)
        self.assertEqual(self.post("/categories/buckets", {"b:Groceries": "x"}).status_code, 400)

    def test_multi_select_per_bucket_is_exclusive(self):
        with Store(self.db) as st:
            ess, non = (b["id"] for b in st.buckets())
        everything = ["Fees", "Groceries", "Utilities"]
        r = self.post(f"/buckets/{ess}/categories", {"all": everything, "cat": ["Groceries", "Utilities"]})
        self.assertEqual(r.headers["Location"], "/categories#buckets")
        with Store(self.db) as st:
            self.assertEqual(st.category_buckets(), {"grocery": ess, "utility": ess})
        # Ticking Groceries in Non-essential moves it there; Essential keeps Utilities.
        self.post(f"/buckets/{non}/categories", {"all": everything, "cat": ["Groceries", "Fees"]})
        with Store(self.db) as st:
            self.assertEqual(st.category_buckets(), {"grocery": non, "utility": ess, "fee": non})
        # Unticking leaves a category without a bucket (and doesn't touch other buckets' categories).
        self.post(f"/buckets/{ess}/categories", {"all": everything, "cat": []})
        with Store(self.db) as st:
            self.assertEqual(st.category_buckets(), {"grocery": non, "fee": non})
        html = self.get("/categories", choose=str(ess))[1]
        self.assertIn(f'id="choose-{ess}" open', html)
        chooser = html.split(f'id="choose-{ess}"')[1].split("</details>")[0]
        groups = {g.split("</h4>")[0].split("</span>")[1].split("<span")[0].strip(): g for g in chooser.split('<div class="check-group')[1:]}
        self.assertEqual(list(groups), ["In Essential", "Without a bucket", "In Non-essential"])
        self.assertIn("<span>Groceries</span>", groups["In Non-essential"])
        self.assertIn("<span>Utilities</span>", groups["Without a bucket"])
        self.assertIn("None yet.", groups["In Essential"])
        card = html.split("<strong>Non-essential</strong>")[1].split("Choose categories")[0]
        self.assertIn('<span class="chip">Fees</span>', card)
        self.assertEqual(self.post("/buckets/9999/categories", {"all": everything}).status_code, 404)

    def test_select_all_without_a_bucket(self):
        with Store(self.db) as st:
            ess, non = (b["id"] for b in st.buckets())
            st.set_category_bucket("Groceries", non)
        html = self.get("/categories", choose=str(ess))[1]
        chooser = html.split(f'id="choose-{ess}"')[1].split("</details>")[0]
        self.assertIn(f'href="/categories?choose={ess}&amp;tick=free#choose-{ess}">Select all 2</a>', chooser)
        html = self.get("/categories", choose=str(ess), tick="free")[1]
        chooser = html.split(f'id="choose-{ess}"')[1].split("</details>")[0]
        self.assertIn('value="Utilities" checked', chooser)  # no bucket: checked
        self.assertIn('value="Fees" checked', chooser)
        self.assertNotIn('value="Groceries" checked', chooser)  # in Non-essential: left alone
        self.assertIn("Checked for Essential, not saved yet", chooser)
        self.assertIn('<label class="check new">', chooser)
        other = html.split(f'id="choose-{non}"')[1].split("</details>")[0]
        self.assertNotIn('value="Utilities" checked', other)  # only the bucket being chosen
        with Store(self.db) as st:
            self.assertEqual(st.category_buckets(), {"grocery": non})  # nothing saved by selecting

    def test_cash_flow_colors_and_split(self):
        html = self.get("/cashflow", month="2026-10")[1]
        self.assertIn("Tip: group categories into buckets", html)
        with Store(self.db) as st:
            ess, non = (b["id"] for b in st.buckets())
            st.set_category_bucket("Groceries", ess)
            st.set_category_bucket("Utilities", ess)
            st.set_category_bucket("Fees", non)
        html = self.get("/cashflow", month="2026-10")[1]
        self.assertIn('class="ycat cf-cat bk-blue bk-cat" id="cat-groceries"', html)
        self.assertIn('<rect class="seg bk-blue"', html)
        split = html.split('class="bucket-split"')[1].split("</div>")[0]
        self.assertIn("Essential <strong>$520.99</strong>", split)  # 450 groceries + 70.99 internet
        self.assertIn("Non-essential <strong>$99.00</strong>", split)
        self.assertIn("No bucket <strong>$30.00</strong>", split)
        self.assertIn('class="bk-blue bk-row"', html.split('id="cat-groceries"')[1].split("</details>")[0])  # its charges
        self.assertIn('class="bk-amber bk-row" title="Non-essential"', html)  # the largest transactions list

    def test_tiles_link_to_their_tables(self):
        html = self.get("/cashflow")[1]
        self.assertIn('<a class="tile t-ok" href="#money-in"', html)
        self.assertIn('<a class="tile t-bad" href="#categories"', html)
        self.assertIn('id="money-in"', html)


if __name__ == "__main__":
    unittest.main()
