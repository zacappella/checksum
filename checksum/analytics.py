"""Cash flow, trends and savings ideas, derived on demand from the stored data (nothing here is cached, so imports,
syncs and resets show up immediately).

What counts:
  * money moving between your own accounts is left out, using the reconciler's rules (transfer pairs, card payments,
    reversed charges, configured patterns), so a card purchase counts once: when it's made, not when the card is paid;
  * negative amounts are spending; positive amounts are income on a bank account and refunds on a card (a refund
    reduces spending in its category);
  * a transaction's category is, in order: the category you gave that transaction, the category you assigned to its
    merchant, the category of the spending-log row it was matched to, the category most often used for the same
    merchant, a built-in or config rule matching its description, else "Uncategorized". Every label then goes through
    category normalization (see categories.py), so "Health care" and "health care " are one category.
"""
from __future__ import annotations

import calendar
import hashlib
import re
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

from .categories import NOT_SPENDING_LABELS as NOT_SPENDING, UNCATEGORIZED, Categorizer, is_savings, not_spending
from .reconcile import PAIR_DAYS, BankRow, Rules, classify_bank, is_apple_cash, reconcile

PARTIAL_MIN_MONTHLY = 5000  # an account spending less than this a month on average can't make a month "partial"
COVERAGE_FOR_BASELINE = 0.7  # a month only counts toward "typical" if this share of its spending has a category

_PREFIX = re.compile(r"^(?:(?:ach|pos|debit card|debit|card|purchase|recurring|mobile banking|online|payment:?\s*ach:?|"
                     r"withdrawal:?|deposit:?)\s+)+", re.I)
_PROCESSOR = re.compile(r"^(?:tst|sq|py|spo|vc|dd|sp|paypal|in|ck|bt|med)\s*\*\s*", re.I)
FEE_RE = re.compile(r"\b(?:annual (?:membership )?fee|late (?:payment )?fee|late charge|overdraft|nsf|"
                    r"foreign transaction fee|wire transfer fee|service (?:fee|charge)|maintenance fee|"
                    r"interest charge|finance charge|fee withdrawal|atm fee)\b", re.I)


# Where a merchant's name ends: card networks append store numbers, towns, streets, states and order ids to it.
_STATES = frozenset("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY "
                    "NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY PR US USA".split())
_NAME_ENDS = frozenset("INC LLC CORP STORE STORES WHSE BY OF AT MACHINE BANKING".split())
_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9'&.\-]*")
_GLUED = re.compile(r"([A-Z]{3,})\d{2,}$")
_DOMAIN = re.compile(r"\w\.[A-Z]{2,}$")


def _code(w: str) -> bool:
    """A store code or number ('F12463', '0365'), as opposed to a name with a digit in it ('1ST', '7-ELEVEN')."""
    return sum(c.isdigit() for c in w) > sum(c.isalpha() for c in w)


def merchant_key(description: str) -> str:
    """A short, stable merchant name, the same for every charge from one store, whatever follows the name:
    'ACH Withdrawal CITY POWER & LIGHT 800...' -> 'CITY POWER', 'Debit QUICKFUEL 572 ... RIVERTON ST' -> 'QUICKFUEL'.

    Leading words (ACH, POS, Debit Card Purchase...), payment-processor prefixes (SQ *, TST*) and leading store codes
    go. The name is then the next word plus at most one more, and it ends early at the first word that is clearly not
    part of a name: one with a digit (store or street number, phone, date, order id), one after a '#' or '*', a single
    letter, a state code, a web address ('AMZN.COM/BILL') or INC, STORE(S), WHSE, BY, OF, AT. A web address as the
    first word is the whole name ('WALMART.COM'). A word run into a number ('DELICATESSE1200', a name field cut off
    and followed by the street number) keeps its letters and ends the name, and a repeated name ('GEICO GEICO PYMT')
    is said once. Apostrophes and trailing dashes go, so
    "MCDONALD'S" and "McDonalds" are one merchant."""
    d = _PROCESSOR.sub("", _PREFIX.sub("", description.strip()))
    words: list[str] = []
    end = 0  # where the last kept word ends
    for m in _WORD.finditer(d):
        w = m.group().rstrip("-.&").replace("'", "").upper()
        glued = _GLUED.match(w)
        if not words:
            if glued:
                return glued[1]
            if len(w) > 1 and not _code(w):
                words.append(w)
                end = m.end()
                if _DOMAIN.search(w):
                    break
            continue
        if glued and not any(c in "#*" for c in d[end:m.start()]):
            words.append(glued[1])
        elif not (len(w) < 2 or any(c.isdigit() for c in w) or w in _STATES or w in _NAME_ENDS or "." in w
                  or w == words[0] or any(c in "#*" for c in d[end:m.start()])):
            words.append(w)
        break
    return " ".join(words) or description.strip()[:24].upper()


def merchant_key_v1(description: str) -> str:
    """The merchant key before schema v9 (the first two words), kept only to move stored decisions to the new key."""
    d = _PROCESSOR.sub("", _PREFIX.sub("", description.strip()))
    words = [w for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9'&.\-]*", d)
             if len(w) > 1 and sum(c.isalpha() for c in w) >= sum(c.isdigit() for c in w)]
    return " ".join(words[:2]).upper() or description.strip()[:24].upper()


def month_of(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def month_range(first: str, last: str) -> list[str]:
    y, m = map(int, first.split("-"))
    out = []
    while f"{y:04d}-{m:02d}" <= last:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def month_bounds(month: str) -> tuple[date, date]:
    y, m = map(int, month.split("-"))
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


@dataclass
class Txn:
    id: int
    account_id: int
    account: str
    kind: str  # bank | card
    posted: date
    amount_cents: int
    description: str
    merchant: str
    flow: str  # spending | income | refund | excluded
    category: str = UNCATEGORIZED
    category_source: str = "none"  # txn | yours | sheet | learned | rule | none
    excluded_why: str = ""
    sheet_links: list = field(default_factory=list)  # spending-log rows this charge matched: (vendor, category, monthly?)
    label: str | None = None  # your name for the recurring charge it belongs to
    row_hash: str = ""
    fee_cents: int = 0  # a transfer that arrived less an instant-transfer fee: the fee, which counts as spending

    @property
    def month(self) -> str:
        return month_of(self.posted)


@dataclass
class MonthFlow:
    month: str
    income: int = 0
    spending: int = 0  # positive number: gross spending minus refunds
    by_category: dict[str, int] = field(default_factory=dict)
    partial: list[str] = field(default_factory=list)  # accounts whose statements don't cover the whole month
    categorized: int = 0  # spending that has a category
    # The part of the surplus moved into savings: money into your savings accounts (interest and dividends aside),
    # plus money categorized as savings or investment going to accounts not imported here. Not spending.
    to_savings: int = 0
    income_by: dict[str, int] = field(default_factory=dict)  # money in by category
    # No statements cover this month yet: the figures come from the spending log (provisional until they arrive).
    provisional: bool = False

    @property
    def coverage(self) -> float:
        return self.categorized / self.spending if self.spending > 0 else 1.0

    @property
    def net(self) -> int:
        """What was saved: money in minus spending (negative: overspent). Shown as "Saved"."""
        return self.income - self.spending

    @property
    def everyday(self) -> int:
        """The rest of the surplus, after what moved into savings: the change left in everyday accounts."""
        return self.net - self.to_savings


@dataclass
class Insight:
    kind: str  # fee | recurring | price_up | spike | small_purchases | uncategorized
    title: str
    detail: str
    annual_cents: int  # estimated yearly savings (0 when it's informational)
    fingerprint: str
    evidence: list[Txn] = field(default_factory=list)


@dataclass
class Recurring:
    """One stream of steady, roughly monthly charges (a merchant can have several: two loans at the same servicer)."""
    merchant: str
    category: str
    months: list[str]
    typical_cents: int  # median monthly charge (positive)
    last_cents: int
    previous_cents: int | None
    account: str
    txns: list = field(default_factory=list)
    name: str | None = None  # yours, e.g. "Subaru car loan"
    sheet: list[str] = field(default_factory=list)  # how it appears in the spending log, e.g. "Chase · Loan · Monthly"

    @property
    def display(self) -> str:
        return self.name or title(self.merchant)

    @property
    def annual_cents(self) -> int:
        return self.typical_cents * 12

    @property
    def day(self) -> int:
        """The usual day of the month it posts."""
        return int(statistics.median(t.posted.day for t in self.txns))

    @property
    def last_date(self) -> date:
        return self.txns[-1].posted

    @property
    def next_date(self) -> date:
        y, m = (self.last_date.year + 1, 1) if self.last_date.month == 12 else (self.last_date.year, self.last_date.month + 1)
        return date(y, m, min(self.day, calendar.monthrange(y, m)[1]))

    def stopped(self, as_of: date) -> bool:
        """No charge for well over a month after it was due: paid off, cancelled, or moved to another account."""
        return as_of > self.next_date + timedelta(days=10)

    @property
    def increased(self) -> bool:
        # A real price rise is small (a cable bill: +1.4%); a jump like $200 -> $450 is a different purchase, not a price.
        return (self.previous_cents is not None and self.last_cents - self.previous_cents >= 50
                and self.previous_cents * 1.01 <= self.last_cents <= self.previous_cents * 1.5
                and abs(self.previous_cents - self.typical_cents) <= 0.15 * self.typical_cents)


@dataclass
class Analysis:
    txns: list[Txn]
    months: list[str]
    flows: dict[str, MonthFlow]
    balances: dict[str, dict[str, int]]  # account -> month -> closing balance (cards: amount owed)
    account_kinds: dict[str, str]
    recurring: list[Recurring]
    provisional_rows: dict[str, list] = field(default_factory=dict)  # month -> spending-log rows behind its figures
    covered_until: date | None = None
    categorizer: Categorizer = field(default_factory=Categorizer)
    fee_category: str = "Fees"  # where instant-transfer fees count

    @property
    def categories(self) -> list[str]:
        totals = Counter()
        for f in self.flows.values():
            totals.update(f.by_category)
        return [c for c, _ in totals.most_common()]

    @property
    def as_of(self) -> date | None:
        """The latest date the data covers."""
        return max((t.posted for t in self.txns), default=None)

    def typical(self, category: str, before: str, n: int = 6) -> tuple[int | None, int]:
        """Median monthly spending in `category` over up to n well-categorized months before `before` (and how many
        months that was). Months where most spending has no category would make every category look low."""
        prior = [m for m in self.months if m < before and not self.flows[m].provisional
                 and self.flows[m].spending > 0  # a month with no spending at all (outside your data) isn't "typical"
                 and self.flows[m].coverage >= COVERAGE_FOR_BASELINE][-n:]
        vals = [self.flows[m].by_category.get(category, 0) for m in prior]
        return (int(statistics.median(vals)) if vals else None), len(vals)


def _fp(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:24]


def build(bank_rows: list[dict], statements: list[dict], sheet=None, bank_for_sheet=None, sheet_months=None,
          rules: Rules | None = None, merchant_categories: dict[str, str] | None = None,
          recurring_names: list[tuple[str, int | None, str]] | None = None,
          covered_until: date | None = None, categorizer: Categorizer | None = None,
          txn_categories: dict[tuple[int, str], str] | None = None,
          savings_accounts: set[int] | None = None) -> Analysis:
    """bank_rows: dicts with id, account_id, account, kind, posted (date), amount_cents, description.
    statements: dicts with account, kind, period_start, period_end (dates), closing_cents."""
    rules = rules or Rules()
    cz = categorizer or Categorizer()
    rows = [BankRow(f"{r['account_id']}|{r['id']}", r["id"], r["account_id"], r["account"], r["posted"],
                    r["amount_cents"], r["description"]) for r in bank_rows]
    fees: dict[str, int] = {}
    excluded = classify_bank(rows, rules, fees=fees)
    kinds = {r["account_id"]: r["kind"] for r in bank_rows}
    txns = []
    for r, b in zip(bank_rows, rows):
        if b.key in excluded:
            flow = "excluded"
        elif r["amount_cents"] < 0:
            flow = "spending"
        else:
            flow = "income" if kinds[r["account_id"]] == "bank" else "refund"
        txns.append(Txn(r["id"], r["account_id"], r["account"], r["kind"], r["posted"], r["amount_cents"],
                        r["description"], merchant_key(r["description"]), flow, excluded_why=excluded.get(b.key, ""),
                        row_hash=r.get("row_hash", ""), fee_cents=fees.get(b.key, 0)))

    # Categories: this transaction's > its merchant's (both yours) > the matched spending-log row's > learned from the
    # same merchant > a description rule. All normalized, so spelling variants count as one category.
    by_id = {t.id: t for t in txns}
    if sheet and sheet_months:
        for res in reconcile(sheet, bank_for_sheet or rows, sheet_months, rules).values():
            for m in res.matches:
                for b in m.bank:
                    t = by_id.get(b.id)
                    if t is None:
                        continue
                    t.sheet_links.append((m.sheet.vendor, m.sheet.category, not m.sheet.day_known))
                    if m.sheet.category:
                        t.category, t.category_source = cz.canonical(m.sheet.category), "sheet"
    # Learned per direction: what you pay a merchant for says nothing about money it sends you (a payment app, a
    # refund), so money in only learns from money in, and money out from money out. Apple Cash never learns: each
    # payment can be for something different, so one's category says nothing about the next.
    learned: dict[tuple[str, bool], Counter] = defaultdict(Counter)
    for t in txns:
        if t.category_source == "sheet" and not is_apple_cash(t.description):
            learned[(t.merchant, t.amount_cents > 0)][t.category] += 1
    for t in txns:
        own = (txn_categories or {}).get((t.account_id, t.row_hash))
        mine = (merchant_categories or {}).get(t.merchant)
        if own:
            t.category, t.category_source = cz.canonical(own), "txn"
        elif mine:
            t.category, t.category_source = cz.canonical(mine), "yours"
        elif t.category_source == "none" and learned.get((t.merchant, t.amount_cents > 0)):
            t.category, t.category_source = learned[(t.merchant, t.amount_cents > 0)].most_common(1)[0][0], "learned"
        elif t.category_source == "none" and t.flow != "excluded":
            ruled = cz.from_rules(t.description)
            # Money in is income unless a rule says it's money moving between accounts.
            if ruled and (t.flow != "income" or not_spending(ruled)):
                t.category, t.category_source = ruled, "rule"
            elif t.flow == "income":
                t.category = "Income"
        # A category you chose beats a description guess that set the transaction aside (a "card payment" that was
        # really a loan payment), though not a matched transfer between two of your own accounts.
        if (t.flow == "excluded" and t.category_source in ("txn", "yours") and not not_spending(t.category)
                and t.excluded_why == "transfer or card payment (by description)"):
            t.flow = "spending" if t.amount_cents < 0 else ("income" if t.kind == "bank" else "refund")
            t.excluded_why = ""
        if t.flow != "excluded" and not_spending(t.category):
            t.flow, t.excluded_why = "excluded", f"category {t.category!r} (not spending)"

    counted = [t for t in txns if t.flow != "excluded"]
    # Every month the data covers: from transactions (even all-transfer months) and statement periods.
    seen = {t.month for t in txns} | {month_of(s[k]) for s in statements for k in ("period_start", "period_end")}
    # Months the spending log already covers but no statement does yet ("in progress").
    in_progress = {f"{s.year:04d}-{s.month:02d}" for s in sheet or []
                   if covered_until and month_bounds(f"{s.year:04d}-{s.month:02d}")[1] > covered_until}
    seen |= in_progress
    months = month_range(min(seen), max(seen)) if seen else []
    flows = {m: MonthFlow(m) for m in months}
    savings_accounts = savings_accounts or set()
    for t in txns:
        if t.account_id in savings_accounts:
            if not t.excluded_why.startswith("ignored by rule"):  # interest and dividends are growth, not saving
                flows[t.month].to_savings += t.amount_cents
        elif is_savings(t.category) and not t.excluded_why.startswith(("transfer from", "transfer to")):
            flows[t.month].to_savings -= t.amount_cents  # to (or back from) savings that aren't imported
    for t in counted:
        f = flows[t.month]
        if t.flow == "income":
            f.income += t.amount_cents
            f.income_by[t.category] = f.income_by.get(t.category, 0) + t.amount_cents
        else:  # spending is positive, a refund reduces it
            f.spending -= t.amount_cents
            f.by_category[t.category] = f.by_category.get(t.category, 0) - t.amount_cents
            if t.category != UNCATEGORIZED:
                f.categorized -= t.amount_cents
    fee_category = cz.builtin("Fees")
    for t in txns:
        if t.fee_cents:
            f = flows[t.month]
            f.spending += t.fee_cents
            f.by_category[fee_category] = f.by_category.get(fee_category, 0) + t.fee_cents
            f.categorized += t.fee_cents

    # In-progress months: figures from the spending log instead (statement transactions there are a fraction at most).
    provisional_rows: dict[str, list] = {}
    for m in sorted(in_progress):
        f = flows[m] = MonthFlow(m, provisional=True)
        rows = provisional_rows[m] = [s for s in sheet if f"{s.year:04d}-{s.month:02d}" == m]
        for s in rows:
            cat = cz.canonical(s.category)
            if is_savings(cat):
                f.to_savings -= s.amount_cents
            if not_spending(cat):
                continue
            if s.amount_cents > 0 and "refund" not in cat.lower():  # a refund reduces spending
                f.income += s.amount_cents
                f.income_by[cat] = f.income_by.get(cat, 0) + s.amount_cents
            else:
                f.spending -= s.amount_cents
                f.by_category[cat] = f.by_category.get(cat, 0) - s.amount_cents
                if cat != UNCATEGORIZED:
                    f.categorized -= s.amount_cents

    # Partial months: an account (that has statements) whose statements don't cover every day of the month.
    covered: dict[str, set[date]] = defaultdict(set)
    span: dict[str, tuple[date, date]] = {}
    for s in statements:
        d = s["period_start"]
        while d <= s["period_end"]:
            covered[s["account"]].add(d)
            d += timedelta(days=1)
        lo, hi = span.get(s["account"], (s["period_start"], s["period_end"]))
        span[s["account"]] = (min(lo, s["period_start"]), max(hi, s["period_end"]))
    # Only accounts that matter for the totals: a rarely used card with a missing statement doesn't change them.
    active_months = max(1, len(months))
    spent_by: Counter = Counter()
    for t in counted:
        if t.flow == "spending":
            spent_by[t.account] -= t.amount_cents
    for m in months:
        if flows[m].provisional:  # no statements yet: "partial" is expected, not a warning
            continue
        first, last = month_bounds(m)
        for acct, days in covered.items():
            if span[acct][0] > last or spent_by[acct] / active_months < PARTIAL_MIN_MONTHLY:
                continue
            missing = sum(1 for i in range((last - first).days + 1) if first + timedelta(days=i) not in days)
            if missing:
                flows[m].partial.append(acct)

    balances: dict[str, dict[str, int]] = defaultdict(dict)
    kinds_by_name: dict[str, str] = {}
    for s in sorted(statements, key=lambda s: s["period_end"]):
        balances[s["account"]][month_of(s["period_end"])] = s["closing_cents"]
        kinds_by_name[s["account"]] = s["kind"]

    return Analysis(txns, months, flows, dict(balances), kinds_by_name, find_recurring(counted, recurring_names),
                    provisional_rows, covered_until, cz, fee_category)


OTHER_SIDE_WITHIN = 0.05  # the other side of an Apple Cash transfer: amounts at most this far apart


def other_sides(a: Analysis) -> list[tuple[Txn, Txn]]:
    """(a line you labelled as a transfer, the line that looks like its other side): Apple Cash lines going opposite
    ways in two accounts, within 4 days and 5%, where the second still counts and has no category you set. The amounts
    don't prove it, so these are only suggested. Closest first, each line used once."""
    cash = [t for t in a.txns if is_apple_cash(t.description)]
    mine = [t for t in cash if t.flow == "excluded" and t.excluded_why.startswith("category")
            and t.category_source in ("txn", "yours")]
    rest = [t for t in cash if t.flow != "excluded" and t.category_source not in ("txn", "yours")]
    found = []
    for t in mine:
        for o in rest:
            gap, size = abs((t.posted - o.posted).days), max(abs(t.amount_cents), abs(o.amount_cents))
            off = abs(t.amount_cents + o.amount_cents)
            if (t.account_id != o.account_id and (t.amount_cents < 0) != (o.amount_cents < 0) and gap <= PAIR_DAYS
                    and off <= OTHER_SIDE_WITHIN * size):
                found.append((off, gap, t.id, o.id, t, o))
    out, used = [], set()
    for *_, t, o in sorted(found, key=lambda x: x[:4]):
        if not used & {t.id, o.id}:
            used |= {t.id, o.id}
            out.append((t, o))
    return sorted(out, key=lambda p: p[1].posted, reverse=True)


def find_recurring(txns: list[Txn], names: list[tuple[str, int | None, str]] | None = None) -> list[Recurring]:
    """Streams of charges from one merchant at a steady amount (within 15%), about a month apart, in at least 3
    different months. A merchant's charges are split by amount first, so two loans at one servicer are two streams.
    names: (merchant, usual amount or None, your name); a name follows its stream through small price changes."""
    by_merchant: dict[str, list[Txn]] = defaultdict(list)
    for t in txns:
        if t.flow == "spending":
            by_merchant[t.merchant].append(t)
    out = []
    for merchant, ts in by_merchant.items():
        clusters: list[list[Txn]] = []
        for t in sorted(ts, key=lambda t: -t.amount_cents):  # by amount, smallest charge first
            if clusters and -t.amount_cents <= -clusters[-1][-1].amount_cents * 1.15:
                clusters[-1].append(t)
            else:
                clusters.append([t])
        found, in_streams = [], 0
        for group in clusters:
            group.sort(key=lambda t: t.posted)
            per_month: dict[str, Txn] = {}
            for t in group:
                per_month.setdefault(t.month, t)  # first charge of each month
            if len(per_month) < 3 or len(group) > 1.5 * len(per_month):  # a store you visit often isn't a subscription
                continue
            dates = [t.posted for t in per_month.values()]
            if not 24 <= statistics.median((b - a).days for a, b in zip(dates, dates[1:])) <= 38:
                continue
            # Bills and loans charge (nearly) the same amount as last month, apart from an occasional price change;
            # pizza every few weeks at about $50 varies every time: a habit, not a recurring charge.
            amounts = [-t.amount_cents for t in per_month.values()]
            pairs = list(zip(amounts, amounts[1:]))
            if sum(abs(b - a) <= 0.03 * a for a, b in pairs) < 0.66 * len(pairs):
                continue
            seq = list(per_month.values())
            in_streams += len(group)
            sheet = Counter()
            for t in seq:
                for vendor, cat, monthly in t.sheet_links:
                    sheet[" · ".join(x for x in (vendor, cat, "Monthly" if monthly else "") if x)] += 1
            # "Previous" = the last amount different from the latest one, so a price rise stays visible after
            # it has been charged twice (Streamly $15.49, $15.49, $16.99, $16.99 -> "went up from $15.49").
            last_amt = -seq[-1].amount_cents
            previous = next((-t.amount_cents for t in reversed(seq[:-1]) if -t.amount_cents != last_amt),
                            -seq[-2].amount_cents if len(seq) > 1 else None)
            found.append(Recurring(merchant, Counter(t.category for t in group).most_common(1)[0][0], list(per_month),
                                   int(statistics.median(-t.amount_cents for t in seq)), last_amt, previous,
                                   seq[-1].account, seq,
                                   sheet=[k for k, _ in sheet.most_common()]))
        # A loan servicer's charges all belong to steady streams; a store you visit often has lots of other
        # charges besides, and any steady-looking amounts there are coincidence.
        span = len({t.month for t in ts})
        if found and (len(ts) - in_streams) <= 1.5 * span:
            out.extend(found)
    for r in out:  # your names: same merchant, and the usual amount within 15% of the one it was named at
        fits = [(abs(r.typical_cents - (anchor or r.typical_cents)), name) for m, anchor, name in names or []
                if m == r.merchant and (anchor is None or abs(r.typical_cents - anchor) <= 0.15 * anchor)]
        if fits:
            r.name = min(fits)[1]
            for t in r.txns:
                t.label = r.name
    return sorted(out, key=lambda r: -r.annual_cents)


def insights(a: Analysis) -> list[Insight]:
    """Rule-based ideas for spending less, each with an estimated yearly saving and the transactions behind it."""
    out: list[Insight] = []
    counted = [t for t in a.txns if t.flow != "excluded"]
    if not a.months:
        return out
    n_months = max(1, len(a.months))
    latest = a.months[-1]

    # Fees and interest: avoidable money
    fees: dict[str, list[Txn]] = defaultdict(list)
    for t in counted:
        if t.flow == "spending" and FEE_RE.search(t.description):
            fees[max(FEE_RE.findall(t.description), key=len).lower()].append(t)  # the most specific name
    for label, ts in fees.items():
        total = -sum(t.amount_cents for t in ts)
        if "annual" in label:
            acct = ts[-1].account
            uses = sum(1 for t in counted if t.account == acct and t.flow == "spending" and not FEE_RE.search(t.description))
            out.append(Insight("fee", f"{acct}: {fmt(-ts[-1].amount_cents)} annual fee",
                               f"{uses} purchase(s) on this card in the last {n_months} month(s). If you don't use its "
                               "perks, ask to downgrade it to a no-fee card (keeps your credit history) or cancel it.",
                               -ts[-1].amount_cents, _fp("fee", acct, label), ts))
        else:
            annual = total * 12 // n_months
            out.append(Insight("fee", f"{label.capitalize()}: {fmt(total)} in {n_months} month(s)",
                               f"{len(ts)} charge(s). Most of these are avoidable (e.g. ACH or Zelle instead of a wire, "
                               "autopay to avoid late fees, paying a card's full balance to avoid interest).",
                               annual, _fp("fee", label), ts))

    # Recurring charges and price increases
    for r in a.recurring:
        if r.increased:
            out.append(Insight("price_up", f"{r.display} went up: {fmt(r.previous_cents)} to {fmt(r.last_cents)}",
                               f"A recurring charge ({r.category}) seen in {len(r.months)} months. Worth checking for a "
                               "promotion that ended or a cheaper plan.",
                               (r.last_cents - r.previous_cents) * 12, _fp("price_up", r.merchant, str(r.last_cents)),
                               r.txns[-3:]))
    subs = [r for r in a.recurring if r.typical_cents < 10000
            and r.category.lower() not in ("loan", "loans", "mortgage", "rent", "utilities", "insurance")]
    if subs:
        total = sum(r.typical_cents for r in subs)
        out.append(Insight("recurring", f"{len(subs)} smaller recurring charge(s): {fmt(total)}/month ({fmt(total * 12)}/year)",
                           "Subscriptions and memberships are easy to forget; cancelling the ones you rarely use is the "
                           "simplest saving: "
                           + ", ".join(f"{r.display} {fmt(r.typical_cents)}" for r in subs) + ".",
                           0, _fp("recurring", *sorted(f"{r.merchant}|{r.typical_cents}" for r in subs)),
                           sorted((t for r in subs for t in r.txns), key=lambda t: t.posted)[-6:]))

    # Category spikes in the latest month vs. its typical month
    f = a.flows[latest]
    for cat, spent in f.by_category.items():
        typical, n = a.typical(cat, latest)
        if typical is None or typical == 0 or n < 2 or cat == UNCATEGORIZED:  # usually $0: irregular, not a spike
            continue
        if spent >= typical * 1.3 and spent - typical >= 5000:
            out.append(Insight("spike", f"{cat}: {fmt(spent)} in {latest}, typically {fmt(typical)}",
                               f"Up {round((spent - typical) * 100 / max(typical, 1))}% on your median of the previous "
                               f"{n} month(s){' (tentative: little history)' if n < 3 else ''}"
                               f"{'; ' + latest + ' is a partial month' if f.partial else ''}"
                               f"{'; ' + latest + ' figures come from your spending log (no statements yet)' if f.provisional else ''}. That's "
                               f"{fmt(spent - typical)} more than usual this month.",
                               0, _fp("spike", cat, latest),
                               sorted([t for t in counted if t.month == latest and t.category == cat],
                                      key=lambda t: t.amount_cents)[:6]))

    # Frequent small purchases at one merchant over the last 90 days
    end = max(t.posted for t in counted)
    recent = [t for t in counted if t.flow == "spending" and t.posted > end - timedelta(days=90) and -t.amount_cents < 2500]
    for merchant, ts in Counter(t.merchant for t in recent).items():
        if ts >= 6:
            group = [t for t in recent if t.merchant == merchant]
            total = -sum(t.amount_cents for t in group)
            yearly = total * 365 // 90
            out.append(Insight("small_purchases", f"{title(merchant)}: {ts} small purchases in 90 days",
                               f"{fmt(total)} in 90 days, about {fmt(yearly)} a year. Halving it would save about "
                               f"{fmt(yearly // 2)} a year.", yearly // 2, _fp("small", merchant), group[-6:]))

    # Uncategorized spending limits every chart: nudge to categorize the biggest merchants
    unc = Counter()
    for t in counted:
        if t.flow == "spending" and t.category == UNCATEGORIZED:
            unc[t.merchant] -= t.amount_cents
    if unc:
        top = unc.most_common(5)
        out.append(Insight("uncategorized", f"{fmt(sum(unc.values()))} of spending has no category",
                           "Categorize the biggest merchants (or single transactions) on the Categories page so trends "
                           "and ideas cover them: "
                           + ", ".join(f"{title(m)} {fmt(v)}" for m, v in top) + ".", 0, _fp("uncategorized")))
    order = {"fee": 0, "price_up": 1, "spike": 2, "small_purchases": 3, "recurring": 4, "uncategorized": 5}
    return sorted(out, key=lambda i: (order[i.kind], -i.annual_cents))


def fmt(cents: int | None) -> str:
    if cents is None:
        return "n/a"
    sign = "-" if cents < 0 else ""
    return f"{sign}${abs(cents) // 100:,}.{abs(cents) % 100:02d}"


def title(merchant: str) -> str:
    return " ".join(w if len(w) <= 3 and w.isupper() and not w.isalpha() else w.capitalize() for w in merchant.split())


@dataclass
class BalanceCheck:
    """How "saved" (money in minus spending) turns into the change in your balances over some months.

    Every imported transaction is either counted (income, spending, refunds) or set aside, so
    saved + everything set aside = the change in all imported balances, exactly. Set-aside money is split into what
    explains the difference: interest and dividends, money sent to (or received from) accounts that aren't imported,
    and transfers between your own accounts whose two sides fall in different periods."""
    months: list[str]
    saved: int
    interest: int  # ignored by rule (dividends, interest paid)
    outside: int  # set aside but one-sided: to/from accounts that aren't imported (by category or description)
    in_transit: int  # transfer pairs and reversals whose other side is outside these months
    bank_change: int  # change in bank balances
    card_change: int  # change in what's owed on cards (positive: paid down)
    outside_items: list[tuple[str, str, int, int]] = field(default_factory=list)  # (merchant, category, count, total)
    outside_txns: list[Txn] = field(default_factory=list)  # the transactions behind `outside`

    @property
    def total(self) -> int:
        """The change in what you have: bank balances minus card balances."""
        return self.bank_change + self.card_change


def balance_check(a: Analysis, months: list[str]) -> BalanceCheck | None:
    """None when none of these months has statements yet (in-progress months come from the spending log)."""
    ms = [m for m in months if m in a.flows and not a.flows[m].provisional]
    if not ms:
        return None
    sel = set(ms)
    txns = [t for t in a.txns if t.month in sel]
    interest = outside = in_transit = bank = card = 0
    items: dict[tuple[str, str], list[int]] = {}
    outside_txns: list[Txn] = []
    for t in txns:
        if t.kind == "bank":
            bank += t.amount_cents
        else:
            card += t.amount_cents  # a card payment (positive) pays the balance down
        if t.flow != "excluded":
            continue
        why = t.excluded_why
        if why.startswith("ignored by rule"):
            interest += t.amount_cents
        elif why.startswith(("transfer from", "transfer to", "reversed", "reversal")):
            in_transit += t.amount_cents + t.fee_cents  # the fee is in spending, so `saved` already has it
        else:
            outside += t.amount_cents
            outside_txns.append(t)
            it = items.setdefault((t.merchant, t.category if t.category != UNCATEGORIZED else why), [0, 0])
            it[0] += 1
            it[1] += t.amount_cents
    saved = sum(a.flows[m].net for m in ms)
    return BalanceCheck(ms, saved, interest, outside, in_transit, bank, card,
                        sorted(((m, c, n, v) for (m, c), (n, v) in items.items()), key=lambda x: x[3]),
                        sorted(outside_txns, key=lambda t: (t.merchant, t.posted)))
