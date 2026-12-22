"""Category normalization and rules.

Spending-log labels are free text, so "Health", "health care" and "Healthcare" would otherwise be three categories.
Three layers keep categories consistent:

  1. automatic: labels that differ only in case, spacing, punctuation, "&"/"and" or a plural are one category, shown
     with the spelling you use most;
  2. your merges: a label (any spelling) can be mapped to another category, or marked "keep separate"; likely
     duplicates and one-off labels are suggested for review, never merged on their own;
  3. built-in rules fill in categories for statement transactions nothing else categorized, from words in the
     description ("PIZZA", "SUNOCO", "INSURANCE"...). A rule's category lands on one of *your* categories when you
     have a matching one ("Dining" -> your "Food"), so rules never create a parallel set of names.
"""
from __future__ import annotations

import difflib
import re
from collections import Counter
from dataclasses import dataclass, field

UNCATEGORIZED = "Uncategorized"
NOT_SPENDING = "Not spending"
KEEP = "\x00keep"  # a decision meaning "this label stays its own category"
# Labels meaning "this isn't spending or income" (money moving to savings, investments or your other accounts).
NOT_SPENDING_LABELS = ("not spending", "transfer", "transfers", "savings", "savings transfer", "transfer from savings",
                       "transfer to savings", "investment", "investments", "saved")


def label_key(label: str) -> str:
    """'Health & Beauty' and 'health and beauties' -> 'health and beauty'."""
    s = re.sub(r"&", " and ", (label or "").lower())
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    words = []
    for w in s.split():
        if len(w) > 4 and w.endswith("ies"):
            w = w[:-3] + "y"
        elif len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
            w = w[:-1]
        words.append(w)
    return " ".join(words)


_NOT_SPENDING_KEYS = {label_key(c) for c in NOT_SPENDING_LABELS}
# The not-spending labels that mean money put aside (counted as saved when it leaves for an account not imported here).
SAVINGS_LABELS = ("savings", "savings transfer", "transfer to savings", "transfer from savings", "investment",
                  "investments", "saved")
_SAVINGS_KEYS = {label_key(c) for c in SAVINGS_LABELS}


def is_savings(category: str | None) -> bool:
    return label_key(category or "") in _SAVINGS_KEYS


def not_spending(category: str | None) -> bool:
    return label_key(category or "") in _NOT_SPENDING_KEYS


@dataclass(frozen=True)
class Rule:
    category: str  # the generic name, used when you have no matching category
    aliases: tuple[str, ...]  # your labels that mean the same thing ("food" for Dining)
    pattern: re.Pattern


def _rule(category: str, aliases: str, words: str) -> Rule:
    return Rule(category, tuple(a.strip() for a in aliases.split(",") if a.strip()),
                re.compile(r"(?<![a-z])(?:" + words + r")", re.I))


# Generic, US-centric description words. Order matters: the first match wins.
DEFAULT_RULES = (
    _rule(NOT_SPENDING, "transfer, transfers, savings transfer, credit card, credit cards, card payment",
          r"ccpymt|card ?payment|crd epay|autopay|payment thank you|transfer (?:to|from)"),
    _rule("Fees", "fee, bank fees, interest", r"annual (?:membership )?fee|late fee|overdraft|wire transfer fee|"
          r"fee withdrawal|interest charge|finance charge|daily cash adjustment|foreign transaction"),
    _rule("Insurance", "insurances", r"insurance|geico|state ?farm|progressive|allstate|lemonade|erie ?ins|usaa|"
          r"liberty mutual|nationwide|farmers ins"),
    _rule("Groceries", "grocery, supermarket, food at home", r"grocer|supermarket|safeway|giant|wegmans|food lion|"
          r"aldi|kroger|whole ?foods|trader joe|sprouts|harris teeter|publix|shoprite|weis|lidl|h-?e-?b\b"),
    _rule("Dining", "food, restaurant, restaurants, eating out, dining out, takeout",
          r"restaurant|pizza|grubhub|doordash|uber ?eats|subway|taco|burger|mcdonald|wendy|chick-?fil|chipotle|"
          r"panera|starbucks|dunkin|cafe|coffee|bakery|deli\b|diner|grill|sushi|bww|wings|noodle|bbq|kitchen|bistro|tst\*"),
    _rule("Alcohol", "liquor, wine, beer, drinks", r"liquor|wine|spirits|beer|brewery|tavern|\bpub\b"),
    _rule("Gas", "fuel, gasoline, gas station", r"sunoco|shell\b|exxon|chevron|\bbp\b|citgo|marathon|wawa|sheetz|"
          r"royal farms|speedway|valero|fuel|gas station"),
    _rule("Pets", "pet, pet care, pet supplies, vet", r"petsmart|petco|pet supplies|\bvet\b|veterinar|animal hosp|"
          r"chewy|\bpets?\b|vet ?clinic|vet\.com"),
    _rule("Health", "health care, healthcare, medical, pharmacy, doctor", r"pharmacy|walgreens|\bcvs\b|rite aid|"
          r"medical|clinic|labcorp|quest diag|dental|dentist|hospital|urgent care|optometr|laborator"),
    _rule("Utilities", "utility, bills, internet, phone", r"verizon|comcast|xfinity|electric|power & light|"
          r"\bpower\b|gas & electric|\bwater\b|sewer|trash|internet|wireless|t-?mobile|at&t"),
    _rule("Subscriptions", "subscription, streaming, memberships", r"netflix|spotify|hulu|disney|apple\.com/bill|"
          r"prime video|youtube|audible|patreon"),
    _rule("Home", "home maint, home maintenance, home improvement, household, household essentials, house",
          r"lowe'?s|home depot|hardware|ikea|wayfair|furniture|desk\b|maids|cleaning|moving|storage|extra space|u-?haul|"
          r"garden"),
    _rule("Transportation", "car, auto, car maint, travel, parking, transport", r"parking|toll\b|ez ?pass|\bmva\b|"
          r"\bdmv\b|safelite|jiffy|auto ?parts|uber\b|lyft|airline|hotel|airbnb"),
    _rule("Shopping", "amazon, retail, stores", r"amazon|target|walmart|wal-mart|best buy|etsy|ebay|costco|"
          r"bookstore"),
)


@dataclass
class Categorizer:
    """Turns raw labels into categories and fills in categories from descriptions.

    labels: every raw label in use with how often (spending-log rows, your merchant and transaction categories);
    merges: label key -> target category name, or KEEP;
    extra_rules: (category, regex) pairs from config.toml, tried before the built-in ones;
    chosen: labels you typed in the app (merchant and transaction categories): never flagged as one-offs."""
    labels: Counter = field(default_factory=Counter)
    merges: dict[str, str] = field(default_factory=dict)
    extra_rules: tuple = ()
    rules: tuple = DEFAULT_RULES
    chosen: frozenset = frozenset()

    def __post_init__(self):
        spellings: dict[str, Counter] = {}
        for label, n in self.labels.items():
            if label and label.strip():
                spellings.setdefault(label_key(label), Counter())[label.strip()] += n
        self._display = {k: c.most_common(1)[0][0] for k, c in spellings.items()}
        self._extra = [(cat, re.compile(p, re.I)) for cat, p in self.extra_rules]

    def canonical(self, label: str | None) -> str:
        """The category a label belongs to: your merge target, or its most-used spelling."""
        if not label or not label.strip():
            return UNCATEGORIZED
        key = label_key(label)
        seen: set[str] = set()
        while key in self.merges and self.merges[key] != KEEP and key not in seen:  # follow merge chains
            seen.add(key)
            target = self.merges[key]
            if label_key(target) == key:
                return target
            key = label_key(target)
            label = target
        if key == label_key(NOT_SPENDING):
            return NOT_SPENDING
        if key == label_key(UNCATEGORIZED):
            return UNCATEGORIZED
        return self._display.get(key, label.strip())

    def categories(self) -> list[str]:
        """Every category currently in use (after merges)."""
        return sorted({self.canonical(lbl) for lbl in self.labels if lbl and lbl.strip()} - {UNCATEGORIZED})

    def from_rules(self, description: str) -> str | None:
        """A category for a description, from your config rules or the built-in ones, landing on your names."""
        for cat, pat in self._extra:
            if pat.search(description):
                return self.canonical(cat)
        for rule in self.rules:
            if rule.pattern.search(description):
                return self._yours(rule)
        return None

    def builtin(self, category: str) -> str:
        """The category of yours that a built-in one means ("Fees" lands on your "Bank fees")."""
        return next((self._yours(r) for r in self.rules if r.category == category), self.canonical(category))

    def _yours(self, rule: Rule) -> str:
        """The built-in rule's category, or the category of yours it means (most-used one if several)."""
        if rule.category == NOT_SPENDING:
            return NOT_SPENDING
        wanted = {label_key(rule.category)} | {label_key(a) for a in rule.aliases}
        mine = Counter()
        for label, n in self.labels.items():
            if label and label_key(label) in wanted:
                mine[self.canonical(label)] += n
        return mine.most_common(1)[0][0] if mine else self.canonical(rule.category)

    def suggestions(self) -> list[dict]:
        """Likely duplicates and one-off labels, for you to merge or keep. Never applied automatically."""
        cats = Counter()
        for label, n in self.labels.items():
            if label and label.strip():
                cats[self.canonical(label)] += n
        decided = set(self.merges)
        out = []
        names = sorted(cats, key=lambda c: -cats[c])
        for c in names:
            key = label_key(c)
            if key in decided or c == UNCATEGORIZED or not_spending(c):  # merging those changes nothing
                continue
            best, why = None, ""
            for other in names:
                if other == c or cats[other] < cats[c] or other in (UNCATEGORIZED,):
                    continue
                ok = label_key(other)
                if ok and (f" {ok} " in f" {key} " or f" {key} " in f" {ok} "):  # "health care" contains "health"
                    best, why = other, f'"{c}" contains "{other}"' if ok in key else f'"{other}" contains "{c}"'
                    break
                if difflib.SequenceMatcher(None, key, ok).ratio() >= 0.84:
                    best, why = other, "looks like a misspelling"
                    break
            if best:
                out.append(dict(label=c, count=cats[c], target=best, why=why))
            elif cats[c] == 1 and key not in {label_key(x) for x in self.chosen}:
                out.append(dict(label=c, count=1, target=None, why="used only once"))
        return out

