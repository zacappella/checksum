"""SQLite storage (stdlib only). Single local user; the database lives outside the repo with 0600 permissions.

Bank side:  accounts -> statements -> bank_txns         (only statements whose balances tie out can be imported)
Sheet side: sheet_tabs -> sheet_entries / sheet_problems (replaced wholesale on each sync of a tab)
Kept as separate tables on purpose: the reconciler will link them, never merge them.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .dedupe import row_hashes
from .models import ParsedStatement, SheetEntry, SheetProblem
from .paths import ensure_private_dir
from .validate import validate

KINDS = ("bank", "card")
OWNERS = ("me", "partner", "joint")
CONTIGUOUS_MAX_DAYS = 4  # statements closer than this are "consecutive" (billing cycles drift a little)

MIGRATIONS = ["""
CREATE TABLE accounts (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  institution TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('bank','card')),
  owner TEXT NOT NULL CHECK (owner IN ('me','partner','joint')),
  last4 TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE statements (
  id INTEGER PRIMARY KEY,
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  source_sha256 TEXT NOT NULL,
  period_start TEXT NOT NULL,
  period_end TEXT NOT NULL,
  opening_cents INTEGER NOT NULL,
  closing_cents INTEGER NOT NULL,
  txn_count INTEGER NOT NULL,
  imported_at TEXT NOT NULL,
  UNIQUE (account_id, period_start, period_end)
);
CREATE TABLE bank_txns (
  id INTEGER PRIMARY KEY,
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  statement_id INTEGER NOT NULL REFERENCES statements(id) ON DELETE CASCADE,
  posted TEXT NOT NULL,
  amount_cents INTEGER NOT NULL,
  description TEXT NOT NULL,
  row_hash TEXT NOT NULL,
  UNIQUE (account_id, row_hash)
);
CREATE INDEX idx_bank_txns_posted ON bank_txns (posted);
CREATE INDEX idx_bank_txns_statement ON bank_txns (statement_id);
CREATE TABLE sheet_tabs (
  tab TEXT PRIMARY KEY,
  year INTEGER NOT NULL,
  month INTEGER NOT NULL,
  rows_read INTEGER NOT NULL,
  entries INTEGER NOT NULL,
  errors INTEGER NOT NULL,
  warnings INTEGER NOT NULL,
  content_hash TEXT NOT NULL,
  synced_at TEXT NOT NULL
);
CREATE TABLE sheet_entries (
  id INTEGER PRIMARY KEY,
  tab TEXT NOT NULL REFERENCES sheet_tabs(tab) ON DELETE CASCADE,
  row_number INTEGER NOT NULL,
  entry_date TEXT NOT NULL,
  amount_cents INTEGER NOT NULL,
  vendor TEXT NOT NULL,
  category TEXT,
  notes TEXT,
  raw TEXT NOT NULL,
  row_hash TEXT NOT NULL,
  UNIQUE (tab, row_number)
);
CREATE INDEX idx_sheet_entries_date ON sheet_entries (entry_date);
CREATE TABLE sheet_problems (
  id INTEGER PRIMARY KEY,
  tab TEXT NOT NULL REFERENCES sheet_tabs(tab) ON DELETE CASCADE,
  row_number INTEGER NOT NULL,
  severity TEXT NOT NULL CHECK (severity IN ('error','warning')),
  message TEXT NOT NULL,
  raw TEXT NOT NULL
);
CREATE TABLE sheet_syncs (
  id INTEGER PRIMARY KEY,
  source TEXT NOT NULL,
  finished_at TEXT NOT NULL,
  ok INTEGER NOT NULL,
  summary TEXT NOT NULL
);
""", """
-- 0 for rows like "Monthly" bills: entry_date is the 1st of the tab's month, the real day is unknown.
ALTER TABLE sheet_entries ADD COLUMN day_known INTEGER NOT NULL DEFAULT 1;
""", """
-- Review decisions on spending-log problems. A problem's fingerprint is its tab, kind and row content (not its row
-- number), so a decision survives re-syncs, which recreate the problems, and rows being inserted above it.
ALTER TABLE sheet_problems ADD COLUMN fingerprint TEXT NOT NULL DEFAULT '';
CREATE INDEX idx_sheet_problems_fp ON sheet_problems (fingerprint);
CREATE TABLE sheet_reviews (
  fingerprint TEXT PRIMARY KEY,
  decision TEXT NOT NULL CHECK (decision IN ('dismissed','confirmed')),
  note TEXT,
  tab TEXT NOT NULL,
  summary TEXT NOT NULL,  -- what was reviewed, still shown after the problem itself is gone
  decided_at TEXT NOT NULL
);
""", """
-- Review decisions on reconciliation findings (sheet vs statements), keyed by a fingerprint of the rows involved.
CREATE TABLE recon_reviews (
  fingerprint TEXT PRIMARY KEY,
  decision TEXT NOT NULL CHECK (decision IN ('dismissed','confirmed')),
  note TEXT,
  month TEXT NOT NULL,
  summary TEXT NOT NULL,
  decided_at TEXT NOT NULL
);
""", """
-- Categories you assign to merchants (they win over the spending log and over learned categories).
CREATE TABLE merchant_categories (
  merchant TEXT PRIMARY KEY,
  category TEXT NOT NULL,
  set_at TEXT NOT NULL
);
-- Decisions on savings ideas: dismissed for good, or snoozed until a date.
CREATE TABLE insight_reviews (
  fingerprint TEXT PRIMARY KEY,
  decision TEXT NOT NULL CHECK (decision IN ('dismissed','snoozed')),
  until TEXT,
  summary TEXT NOT NULL,
  decided_at TEXT NOT NULL
);
""", """
-- Your names for recurring charges ("Subaru car loan"): a merchant plus the usual amount it was named at, so two
-- loans at one servicer can have different names and a name survives small price changes.
CREATE TABLE recurring_names (
  id INTEGER PRIMARY KEY,
  merchant TEXT NOT NULL,
  anchor_cents INTEGER,
  name TEXT NOT NULL,
  set_at TEXT NOT NULL,
  UNIQUE (merchant, anchor_cents)
);
""", """
-- Your decisions on category labels: merge a label (any spelling: keyed by its normalized form) into another
-- category, or keep it separate (target NULL), which also stops it being suggested.
CREATE TABLE category_merges (
  label_key TEXT PRIMARY KEY,
  label TEXT NOT NULL,
  target TEXT,
  set_at TEXT NOT NULL
);
-- A category for one transaction (a one-off like a house deposit), by account and content hash so it survives
-- re-importing the statement. Wins over every other category.
CREATE TABLE txn_categories (
  account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  row_hash TEXT NOT NULL,
  category TEXT NOT NULL,
  set_at TEXT NOT NULL,
  PRIMARY KEY (account_id, row_hash)
);
""", """
-- Whether money moved into a bank account counts as saved: 1 yes, 0 no, NULL decided by its name.
ALTER TABLE accounts ADD COLUMN savings INTEGER CHECK (savings IN (0, 1));
"""]


def _v9_merchant_keys(conn: sqlite3.Connection) -> None:
    """The merchant key stopped at the store number, town or street (so 'QUICKFUEL RIVERTON' and 'QUICKFUEL HARBOR' are
    now both 'QUICKFUEL'): your merchant categories and recurring-charge names move to the new keys. An old key goes to
    the new key(s) its charges now have (or, with no charges, to the new key of the old key itself). Where old keys
    that merge had different categories, the one covering more charges wins and the other is kept in merchant_merges
    for the Categories page to show."""
    from collections import Counter, defaultdict

    from .analytics import merchant_key, merchant_key_v1

    conn.execute("""CREATE TABLE merchant_merges (
  id INTEGER PRIMARY KEY,
  merchant TEXT NOT NULL,      -- the new key
  kind TEXT NOT NULL CHECK (kind IN ('category', 'name')),
  kept TEXT NOT NULL,          -- the category or name that now applies
  dropped TEXT NOT NULL,       -- the one that lost
  detail TEXT NOT NULL,        -- which old names they came from, and how many charges each covered
  merged_at TEXT NOT NULL
)""")
    moves: dict[str, Counter] = defaultdict(Counter)  # old key -> new keys, by number of charges
    amounts: dict[tuple[str, str], list[int]] = defaultdict(list)
    for (desc, cents) in conn.execute("SELECT description, amount_cents FROM bank_txns"):
        old, new = merchant_key_v1(desc), merchant_key(desc)
        moves[old][new] += 1
        amounts[(old, new)].append(abs(cents))

    def targets(old: str) -> Counter:
        return moves.get(old) or Counter({merchant_key(old): 0})

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    cats: dict[str, dict[str, list]] = defaultdict(dict)  # new key -> category (folded) -> [charges, set_at, label, olds]
    for old, category, set_at in conn.execute("SELECT merchant, category, set_at FROM merchant_categories").fetchall():
        for new, n in targets(old).items():
            c = cats[new].setdefault(category.strip().casefold(), [0, "", category, []])
            c[0] += n
            c[1] = max(c[1], set_at)
            c[3].append(f"{old} ({n} charge{'s' if n != 1 else ''})")
    conn.execute("DELETE FROM merchant_categories")
    for new, options in cats.items():
        ranked = sorted(options.values(), key=lambda c: (c[0], c[1]), reverse=True)  # more charges, then more recent
        win = ranked[0]
        conn.execute("INSERT INTO merchant_categories (merchant, category, set_at) VALUES (?,?,?)", (new, win[2], win[1]))
        for lost in ranked[1:]:
            conn.execute("INSERT INTO merchant_merges (merchant, kind, kept, dropped, detail, merged_at) VALUES "
                         "(?, 'category', ?, ?, ?, ?)", (new, win[2], lost[2],
                                                         f"{win[2]}: {', '.join(win[3])}; {lost[2]}: {', '.join(lost[3])}", now))

    names: dict[tuple[str, int | None], list] = {}
    for old, anchor, name, set_at in conn.execute(
            "SELECT merchant, anchor_cents, name, set_at FROM recurring_names ORDER BY set_at").fetchall():
        # A name belongs to one stream of charges: the new key with the most charges near its amount.
        def near(new: str) -> int:
            return sum(anchor is None or abs(c - anchor) <= 0.15 * anchor for c in amounts.get((old, new), []))
        new = max(targets(old), key=lambda k: (near(k), targets(old)[k]))
        prev = names.get((new, anchor))
        if prev and prev[0] != name:  # later decision wins, the earlier one is shown
            conn.execute("INSERT INTO merchant_merges (merchant, kind, kept, dropped, detail, merged_at) VALUES "
                         "(?, 'name', ?, ?, ?, ?)", (new, name, prev[0], f"{name}: {old}; {prev[0]}: {prev[2]}", now))
        names[(new, anchor)] = [name, set_at, old]
    conn.execute("DELETE FROM recurring_names")
    for (new, anchor), (name, set_at, _) in names.items():
        conn.execute("INSERT INTO recurring_names (merchant, anchor_cents, name, set_at) VALUES (?,?,?,?)",
                     (new, anchor, name, set_at))


MIGRATIONS.append(_v9_merchant_keys)  # v9: a data migration, so it's code rather than SQL
MIGRATIONS.append("""
-- Buckets group categories (Essential, Non-essential, and any you add), each with a color used on Cash flow.
CREATE TABLE IF NOT EXISTS buckets (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  color TEXT NOT NULL,
  position INTEGER NOT NULL,
  created_at TEXT NOT NULL
);
INSERT OR IGNORE INTO buckets (name, color, position, created_at) VALUES ('Essential', 'blue', 1, datetime('now')),
                                                               ('Non-essential', 'amber', 2, datetime('now'));
-- Which bucket a category is in, keyed by the category's normalized label (so every spelling follows it).
CREATE TABLE IF NOT EXISTS category_buckets (
  label_key TEXT PRIMARY KEY,
  label TEXT NOT NULL,
  bucket_id INTEGER NOT NULL REFERENCES buckets(id) ON DELETE CASCADE,
  set_at TEXT NOT NULL
);
""")  # v10

MIGRATIONS.append("""
-- The spending log kept in Checksum. Rows brought in from a synced spreadsheet keep that row's key (tab|row_hash), so
-- the spreadsheet row isn't counted a second time; amount_cents: negative = money out, as everywhere.
CREATE TABLE IF NOT EXISTS log_entries (
  id INTEGER PRIMARY KEY,
  entry_date TEXT NOT NULL,
  day_known INTEGER NOT NULL DEFAULT 1,
  amount_cents INTEGER NOT NULL,
  vendor TEXT NOT NULL,
  category TEXT,
  notes TEXT,
  sheet_key TEXT UNIQUE,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_log_entries_date ON log_entries (entry_date);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
""")  # v11

def _v12_bills(conn: sqlite3.Connection) -> None:
    """Monthly bills: logged with a click each month (not automatically, so a changed amount gets seen). A bill's
    vendor, category, amount and day are what it was set up with; once logged, the latest month's entry is used
    instead, so editing that entry updates the bill. day NULL: no exact day. Months are 'YYYY-MM'; stopped: the first
    month it's not due."""
    conn.execute("""CREATE TABLE IF NOT EXISTS bills (
  id INTEGER PRIMARY KEY,
  vendor TEXT NOT NULL,
  category TEXT,
  amount_cents INTEGER NOT NULL,
  day INTEGER,
  started TEXT NOT NULL,
  stopped TEXT,
  created_at TEXT NOT NULL
)""")
    if "bill_id" not in {r[1] for r in conn.execute("PRAGMA table_info(log_entries)")}:
        conn.execute("ALTER TABLE log_entries ADD COLUMN bill_id INTEGER REFERENCES bills (id)")


MIGRATIONS.append(_v12_bills)  # v12

MIGRATIONS.append("""
-- Your decisions on vendor names, like category_merges: merge a vendor (any spelling: keyed by its normalized form)
-- into another, or keep it separate (target NULL), which also stops it being suggested. Checksum's own entries are
-- renamed; spreadsheet rows are read under the merged name (the spreadsheet isn't changed).
CREATE TABLE IF NOT EXISTS vendor_merges (
  vendor_key TEXT PRIMARY KEY,
  vendor TEXT NOT NULL,
  target TEXT,
  set_at TEXT NOT NULL
);
""")  # v13

BUCKET_COLORS = ("blue", "amber", "teal", "violet", "rose", "green", "slate")

ISSUE_STATUSES = ("open", "confirmed", "dismissed")  # confirmed = "needs fixing"


def problem_fingerprints(tab: str, problems) -> list[str]:
    """One stable id per problem: tab, severity, message with numbers blanked (so "as row 39" survives rows being
    inserted), the row's cells, and which repeat of an identical problem it is."""
    seen: dict[str, int] = {}
    out = []
    for p in problems:
        get = p.__getitem__ if isinstance(p, sqlite3.Row) else lambda k: getattr(p, k)  # stored rows or SheetProblems
        raw = get("raw") if isinstance(get("raw"), (list, tuple)) else json.loads(get("raw"))
        base = json.dumps([tab, get("severity"), re.sub(r"\d+", "#", get("message")), list(raw)])
        n = seen.get(base, 0)
        seen[base] = n + 1
        out.append(hashlib.sha256(f"{base}|{n}".encode()).hexdigest()[:24])
    return out


class StoreError(Exception):
    pass


class ImportRejected(StoreError):
    """The statement's balances don't tie out (or it doesn't fit the account); nothing was stored."""


class AlreadyImported(StoreError):
    def __init__(self, statement_id: int, message: str):
        super().__init__(message)
        self.statement_id = statement_id


@dataclass(frozen=True)
class Account:
    id: int
    name: str
    institution: str
    kind: str
    owner: str
    last4: str | None
    created_at: str
    savings_setting: int | None = None  # 1/0 set by you; None: decided by the name

    @property
    def is_savings(self) -> bool:
        """Money moved into it counts as saved. Bank accounts named like savings or money market are, unless you say
        otherwise."""
        if self.kind != "bank":
            return False
        if self.savings_setting is not None:
            return bool(self.savings_setting)
        return bool(SAVINGS_NAME.search(self.name))


@dataclass
class ImportResult:
    statement_id: int
    new: int
    duplicates: int
    warnings: list[str] = field(default_factory=list)


LOG_TAB = "Checksum log"  # what log entries are called where spreadsheet rows show their tab


def log_row(r: sqlite3.Row):
    """A Checksum log entry in the shape the reconciler and the analysis use for spreadsheet rows."""
    from .reconcile import SheetRow

    d = date.fromisoformat(r["entry_date"])
    return SheetRow(f"log|{r['id']}", LOG_TAB, d.year, d.month, r["id"], d, bool(r["day_known"]), r["amount_cents"],
                    r["vendor"], r["category"])


def suggest_account(accounts, stmt: ParsedStatement, *, strict: bool = False):
    """The stored account this statement belongs to, or None when it isn't clear: same kind; same institution (when
    not strict, any institution if none matches: fine for a default the user confirms, never for unattended imports);
    and, when the PDF prints a sub-account id (credit-union shares), last4 equal to that id."""
    pool = [a for a in accounts if a.kind == stmt.kind.value]
    same_inst = [a for a in pool if a.institution.strip().lower() == stmt.institution.strip().lower()]
    pool = same_inst if (same_inst or strict) else pool
    if stmt.account_key:
        pool = [a for a in pool if a.last4 and a.last4 == stmt.account_key[-4:]]
    return pool[0].id if len(pool) == 1 else None


def reset_database(path: Path) -> list[Path]:
    """Delete the database (and SQLite's side files) so the next run starts fresh. Returns what was deleted."""
    path = Path(path)
    gone = []
    for p in (path, *(path.with_name(path.name + sfx) for sfx in ("-wal", "-shm", "-journal"))):
        if p.exists():
            p.unlink()
            gone.append(p)
    return gone


def default_account_name(stmt: ParsedStatement) -> str:
    """"Maple CU" + "CHECKING" / "0001" -> "Maple CU Checking 0001"; a card statement -> its institution."""
    if not stmt.account_label:
        return stmt.institution
    return " ".join(x for x in (stmt.institution, stmt.account_label.title(), stmt.account_key) if x)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


SAVINGS_NAME = re.compile(r"\bsavings?\b|money ?market", re.I)


def _account(r: sqlite3.Row) -> Account:
    return Account(r["id"], r["name"], r["institution"], r["kind"], r["owner"], r["last4"], r["created_at"],
                   r["savings"])


class Store:
    def __init__(self, path: str | Path):
        self.path = str(path)
        memory = self.path == ":memory:"
        if not memory:
            ensure_private_dir(Path(self.path).parent)
        self.conn = sqlite3.connect(self.path, timeout=10)
        self.conn.row_factory = sqlite3.Row
        try:
            self.conn.execute("PRAGMA foreign_keys = ON")
            self._migrate()
        except BaseException:
            self.conn.close()  # don't leak the connection when the database can't be used
            raise
        if not memory:
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _migrate(self) -> None:
        v = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if v > len(MIGRATIONS):
            raise StoreError(f"database schema v{v} is newer than this version of Checksum understands")
        for i in range(v, len(MIGRATIONS)):
            step = MIGRATIONS[i]
            if isinstance(step, str):
                self.conn.executescript(f"BEGIN;\n{step}\nPRAGMA user_version = {i + 1};\nCOMMIT;")
                continue
            self.conn.execute("BEGIN")
            try:
                step(self.conn)
                self.conn.execute(f"PRAGMA user_version = {i + 1}")
                self.conn.commit()
            except BaseException:
                self.conn.rollback()
                raise
        self._backfill_fingerprints()

    def _backfill_fingerprints(self) -> None:
        """Problems stored before fingerprints existed get theirs (in the order they were stored)."""
        tabs = [r["tab"] for r in self.conn.execute("SELECT DISTINCT tab FROM sheet_problems WHERE fingerprint = ''")]
        with self.conn:
            for tab in tabs:
                rows = self.conn.execute("SELECT * FROM sheet_problems WHERE tab=? ORDER BY id", (tab,)).fetchall()
                for r, fp in zip(rows, problem_fingerprints(tab, rows)):
                    self.conn.execute("UPDATE sheet_problems SET fingerprint=? WHERE id=?", (fp, r["id"]))

    @property
    def schema_version(self) -> int:
        return self.conn.execute("PRAGMA user_version").fetchone()[0]

    # ---------- accounts ----------

    @staticmethod
    def _check_account(name: str, institution: str, kind: str, owner: str, last4: str | None) -> None:
        if not 1 <= len(name) <= 60:
            raise StoreError("Account name must be 1-60 characters.")
        if len(institution) > 60:
            raise StoreError("Institution must be at most 60 characters.")
        if kind not in KINDS:
            raise StoreError(f"Account kind must be one of {KINDS}.")
        if owner not in OWNERS:
            raise StoreError(f"Owner must be one of {OWNERS}.")
        if last4 is not None and not re.fullmatch(r"\d{4}", last4):
            raise StoreError("last4 must be exactly four digits (never store a full account number).")

    def create_account(self, name: str, institution: str, kind: str, owner: str, last4: str | None = None) -> Account:
        name = (name or "").strip()
        self._check_account(name, institution, kind, owner, last4)
        try:
            with self.conn:
                cur = self.conn.execute(
                    "INSERT INTO accounts (name, institution, kind, owner, last4, created_at) VALUES (?,?,?,?,?,?)",
                    (name, institution, kind, owner, last4, _now()))
        except sqlite3.IntegrityError:
            raise StoreError(f"An account named {name!r} already exists.")
        return self.account(cur.lastrowid)

    _KEEP = object()

    def update_account(self, account_id: int, *, name=_KEEP, institution=_KEEP, kind=_KEEP, owner=_KEEP,
                       last4=_KEEP, savings=_KEEP) -> Account:
        """Change any of the fields (last4=None clears it). The type can't change once statements are stored,
        since they were checked as bank or card statements."""
        cur = self.account(account_id)
        if cur is None:
            raise StoreError("No such account.")
        keep = Store._KEEP
        new = dict(name=cur.name if name is keep else (name or "").strip(),
                   institution=cur.institution if institution is keep else (institution or "").strip() or "Unknown",
                   kind=cur.kind if kind is keep else kind, owner=cur.owner if owner is keep else owner,
                   last4=cur.last4 if last4 is keep else (last4 or None))
        self._check_account(**new)
        if new["kind"] != cur.kind and self.statements(account_id):
            raise StoreError(f"{cur.name!r} already has {cur.kind} statements; its type can't change.")
        savings = cur.savings_setting if savings is keep else (None if savings is None else int(bool(savings)))
        try:
            with self.conn:
                self.conn.execute("UPDATE accounts SET name=?, institution=?, kind=?, owner=?, last4=?, savings=? "
                                  "WHERE id=?", (*new.values(), savings, account_id))
        except sqlite3.IntegrityError:
            raise StoreError(f"An account named {new['name']!r} already exists.")
        return self.account(account_id)

    def account(self, account_id: int) -> Account | None:
        r = self.conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
        return _account(r) if r else None

    def find_account(self, name_or_id: str) -> Account | None:
        if str(name_or_id).isdigit():
            a = self.account(int(name_or_id))
            if a:
                return a
        r = self.conn.execute("SELECT * FROM accounts WHERE name = ?", (str(name_or_id),)).fetchone()
        return _account(r) if r else None

    def accounts(self) -> list[Account]:
        return [_account(r) for r in self.conn.execute("SELECT * FROM accounts ORDER BY name COLLATE NOCASE")]

    def account_stats(self) -> dict[int, dict]:
        rows = self.conn.execute("""
            SELECT a.id, COUNT(DISTINCT s.id) AS statements,
                   (SELECT COUNT(*) FROM bank_txns t WHERE t.account_id = a.id) AS txns,
                   MIN(s.period_start) AS first, MAX(s.period_end) AS last
            FROM accounts a LEFT JOIN statements s ON s.account_id = a.id GROUP BY a.id""")
        return {r["id"]: dict(r) for r in rows}

    # ---------- statements ----------

    def import_statement(self, account_id: int, stmt: ParsedStatement, *, replace: bool = False) -> ImportResult:
        report = validate(stmt)
        if not report.ok:  # enforced here, not just in the UI: unverified data never enters the database
            raise ImportRejected("Statement does not tie out: " + "; ".join(report.problems))
        acct = self.account(account_id)
        if acct is None:
            raise StoreError("No such account.")
        if acct.kind != stmt.kind.value:
            raise ImportRejected(f"{acct.name!r} is a {acct.kind} account but this statement is a {stmt.kind.value} statement.")

        start, end = stmt.period_start.isoformat(), stmt.period_end.isoformat()
        existing = self.conn.execute(
            "SELECT id FROM statements WHERE account_id=? AND period_start=? AND period_end=?",
            (account_id, start, end)).fetchone()
        if existing and not replace:
            raise AlreadyImported(existing["id"], f"This period ({start} to {end}) is already imported for {acct.name!r}.")

        hashes = row_hashes(str(account_id), stmt.transactions)
        with self.conn:  # one transaction: all or nothing
            if existing:
                self.conn.execute("DELETE FROM statements WHERE id = ?", (existing["id"],))
            sid = self.conn.execute(
                """INSERT INTO statements (account_id, source_sha256, period_start, period_end, opening_cents,
                   closing_cents, txn_count, imported_at) VALUES (?,?,?,?,?,?,?,?)""",
                (account_id, stmt.source_sha256, start, end, stmt.opening_cents, stmt.closing_cents,
                 len(stmt.transactions), _now())).lastrowid
            new = 0
            for t, h in zip(stmt.transactions, hashes):
                cur = self.conn.execute(
                    """INSERT INTO bank_txns (account_id, statement_id, posted, amount_cents, description, row_hash)
                       VALUES (?,?,?,?,?,?) ON CONFLICT (account_id, row_hash) DO NOTHING""",
                    (account_id, sid, t.posted.isoformat(), t.amount_cents, t.description, h))
                new += cur.rowcount
        warnings = self._continuity(account_id, sid, stmt)
        dupes = len(stmt.transactions) - new
        if dupes:
            warnings.append(f"{dupes} transaction(s) were already imported from another statement (overlapping periods); "
                            "they were not duplicated.")
        return ImportResult(sid, new, dupes, warnings)

    def _continuity(self, account_id: int, sid: int, stmt: ParsedStatement) -> list[str]:
        """Compare with neighbouring statements of the same account: gaps, overlaps, balance hand-offs."""
        start, end = stmt.period_start, stmt.period_end
        warns = []
        prev = self.conn.execute(
            "SELECT * FROM statements WHERE account_id=? AND id<>? AND period_end < ? ORDER BY period_end DESC LIMIT 1",
            (account_id, sid, start.isoformat())).fetchone()
        nxt = self.conn.execute(
            "SELECT * FROM statements WHERE account_id=? AND id<>? AND period_start > ? ORDER BY period_start LIMIT 1",
            (account_id, sid, end.isoformat())).fetchone()
        overlap = self.conn.execute(
            "SELECT * FROM statements WHERE account_id=? AND id<>? AND period_start <= ? AND period_end >= ?",
            (account_id, sid, end.isoformat(), start.isoformat())).fetchall()
        for o in overlap:
            warns.append(f"Overlaps the already-imported statement for {o['period_start']} to {o['period_end']}.")
        # A gap the balance carries across unchanged had no activity: banks often issue no statement then.
        if prev:
            gap = (start - date.fromisoformat(prev["period_end"])).days
            if gap > CONTIGUOUS_MAX_DAYS and prev["closing_cents"] != stmt.opening_cents:
                warns.append(f"No statement covers {prev['period_end']} to {start.isoformat()}: a statement may be missing.")
            elif prev["closing_cents"] != stmt.opening_cents:
                warns.append(f"Opening balance {stmt.opening_cents/100:,.2f} differs from the previous statement's closing "
                             f"balance {prev['closing_cents']/100:,.2f}.")
        if nxt:
            gap = (date.fromisoformat(nxt["period_start"]) - end).days
            if gap > CONTIGUOUS_MAX_DAYS and nxt["opening_cents"] != stmt.closing_cents:
                warns.append(f"No statement covers {end.isoformat()} to {nxt['period_start']}: a statement may be missing.")
            elif nxt["opening_cents"] != stmt.closing_cents:
                warns.append(f"Closing balance {stmt.closing_cents/100:,.2f} differs from the next statement's opening "
                             f"balance {nxt['opening_cents']/100:,.2f}.")
        return warns

    def has_statement(self, account_id: int, stmt: ParsedStatement) -> bool:
        return self.conn.execute(
            "SELECT 1 FROM statements WHERE account_id=? AND period_start=? AND period_end=?",
            (account_id, stmt.period_start.isoformat(), stmt.period_end.isoformat())).fetchone() is not None

    def statements(self, account_id: int) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM statements WHERE account_id=? ORDER BY period_start DESC",
                                 (account_id,)).fetchall()

    def statement(self, statement_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM statements WHERE id=?", (statement_id,)).fetchone()

    def transactions(self, statement_id: int) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM bank_txns WHERE statement_id=? ORDER BY posted, id",
                                 (statement_id,)).fetchall()

    # ---- reconciliation ----

    def recon_inputs(self):
        """Everything the reconciler needs: sheet rows of every synced tab, bank/card transactions around those
        months, and the months themselves."""
        from .reconcile import BankRow, SheetRow, month_bounds

        tabs = self.sheet_tabs()
        months = sorted({(t["year"], t["month"]) for t in tabs})
        if not months and not self.conn.execute("SELECT 1 FROM log_entries LIMIT 1").fetchone():
            return [], [], []
        brought_in = self.brought_in_keys()  # counted through their Checksum copy
        vendor = self.vendor_namer()
        sheet = [SheetRow(f"{r['tab']}|{r['row_hash']}", r["tab"], r["year"], r["month"], r["row_number"],
                          date.fromisoformat(r["entry_date"]), bool(r["day_known"]), r["amount_cents"], vendor(r["vendor"]),
                          r["category"])
                 for r in self.conn.execute("""SELECT e.*, t.year, t.month FROM sheet_entries e
                                               JOIN sheet_tabs t ON t.tab = e.tab ORDER BY e.tab, e.row_number""")
                 if f"{r['tab']}|{r['row_hash']}" not in brought_in]
        sheet += [log_row(r) for r in self.conn.execute("SELECT * FROM log_entries ORDER BY entry_date, id")]
        months = sorted(set(months) | {(s.year, s.month) for s in sheet})
        if not months:
            return [], [], []
        lo = month_bounds(*months[0])[0] - timedelta(days=15)
        hi = month_bounds(*months[-1])[1] + timedelta(days=15)
        bank = [BankRow(f"{r['account_id']}|{r['row_hash']}", r["id"], r["account_id"], r["account_name"],
                        date.fromisoformat(r["posted"]), r["amount_cents"], r["description"])
                for r in self.conn.execute("""SELECT t.*, a.name AS account_name FROM bank_txns t
                                              JOIN accounts a ON a.id = t.account_id
                                              WHERE t.posted BETWEEN ? AND ? ORDER BY t.posted, t.id""",
                                           (lo.isoformat(), hi.isoformat()))]
        return sheet, bank, months

    def statements_cover_until(self) -> date | None:
        """The date up to which statements cover every regularly used account: the earliest of their latest statement
        ends. Later dates are "in progress" (spending-log rows there wait instead of becoming findings), since a row
        could belong to an account whose statement hasn't arrived. Accounts with on average less than $50 a month
        going out (a card you rarely use, which may not get a statement every month) don't hold it back; without
        any regularly used account, it's the latest statement end."""
        from .analytics import PARTIAL_MIN_MONTHLY

        rows = self.conn.execute(
            """SELECT s.account_id, MIN(s.period_start) AS first, MAX(s.period_end) AS last,
                      (SELECT COALESCE(-SUM(t.amount_cents), 0) FROM bank_txns t
                        WHERE t.account_id = s.account_id AND t.amount_cents < 0) AS out_cents
               FROM statements s GROUP BY s.account_id""").fetchall()
        if not rows:
            return None
        ends = []
        for r in rows:
            days = (date.fromisoformat(r["last"]) - date.fromisoformat(r["first"])).days + 1
            if r["out_cents"] * 30 / max(days, 30) >= PARTIAL_MIN_MONTHLY:
                ends.append(date.fromisoformat(r["last"]))
        return min(ends) if ends else max(date.fromisoformat(r["last"]) for r in rows)

    def recon_decisions(self) -> dict[str, sqlite3.Row]:
        return {r["fingerprint"]: r for r in self.conn.execute("SELECT * FROM recon_reviews")}

    def decide_finding(self, fingerprint: str, decision: str, month: str, summary: str, note: str | None = None) -> None:
        if decision == "reopen":
            with self.conn:
                self.conn.execute("DELETE FROM recon_reviews WHERE fingerprint=?", (fingerprint,))
            return
        if decision not in ("dismissed", "confirmed"):
            raise StoreError("Decision must be dismissed, confirmed or reopen.")
        note = (note or "").strip()[:500] or None
        with self.conn:
            self.conn.execute("""INSERT INTO recon_reviews (fingerprint, decision, note, month, summary, decided_at)
                                 VALUES (?,?,?,?,?,?) ON CONFLICT (fingerprint) DO UPDATE SET decision=excluded.decision,
                                 note=excluded.note, summary=excluded.summary, decided_at=excluded.decided_at""",
                              (fingerprint, decision, note, month, summary[:300], _now()))

    # ---- analytics ----

    def analysis(self, rules=None):
        """Cash flow, categories, balances and recurring charges, computed from what's stored right now."""
        from .analytics import build

        bank = [dict(id=r["id"], account_id=r["account_id"], account=r["name"], kind=r["kind"],
                     posted=date.fromisoformat(r["posted"]), amount_cents=r["amount_cents"], description=r["description"],
                     row_hash=r["row_hash"])
                for r in self.conn.execute("""SELECT t.*, a.name, a.kind FROM bank_txns t JOIN accounts a ON a.id = t.account_id
                                              ORDER BY t.posted, t.id""")]
        statements = [dict(account=r["name"], kind=r["kind"], period_start=date.fromisoformat(r["period_start"]),
                           period_end=date.fromisoformat(r["period_end"]), closing_cents=r["closing_cents"])
                      for r in self.conn.execute("SELECT s.*, a.name, a.kind FROM statements s JOIN accounts a ON a.id = s.account_id")]
        sheet, sheet_bank, months = self.recon_inputs()
        return build(bank, statements, sheet, sheet_bank, months, rules, self.merchant_categories(), self.recurring_names(),
                     self.statements_cover_until(), self.categorizer(rules), self.txn_categories(),
                     {a.id for a in self.accounts() if a.is_savings})

    def categorizer(self, rules=None):
        """Category normalization from every label in use and your merge decisions."""
        from collections import Counter

        from .categories import KEEP, Categorizer

        labels, chosen = Counter(), set()
        for table in ("sheet_entries", "log_entries", "merchant_categories", "txn_categories"):
            for r in self.conn.execute(f"SELECT category AS c, COUNT(*) AS n FROM {table} GROUP BY category"):
                if r["c"] and r["c"].strip():
                    labels[r["c"].strip()] += r["n"]
                    if table != "sheet_entries":
                        chosen.add(r["c"].strip())
        merges = {}
        for r in self.conn.execute("SELECT * FROM category_merges"):
            merges[r["label_key"]] = r["target"] if r["target"] else KEEP
            if r["target"]:
                labels[r["target"]] += 0  # a target you typed is a category even before anything uses it
        return Categorizer(labels, merges, tuple(getattr(rules, "category_rules", ()) or ()), chosen=frozenset(chosen))

    # ---- the spending log kept in Checksum ----

    def log_entries(self, month: str | None = None) -> list[sqlite3.Row]:
        if month:
            return list(self.conn.execute("SELECT * FROM log_entries WHERE substr(entry_date, 1, 7) = ? "
                                          "ORDER BY entry_date, id", (month,)))
        return list(self.conn.execute("SELECT * FROM log_entries ORDER BY entry_date, id"))

    def log_entry(self, entry_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM log_entries WHERE id=?", (entry_id,)).fetchone()

    @staticmethod
    def _check_log(entry_date: date, amount_cents: int, vendor: str, category: str | None, notes: str | None) -> None:
        if not isinstance(entry_date, date):
            raise StoreError("A date is needed.")
        if not amount_cents:
            raise StoreError("An amount is needed.")
        if abs(amount_cents) > 10 ** 11:
            raise StoreError("That amount is too large.")
        if not (vendor or "").strip() or len(vendor) > 80:
            raise StoreError("A vendor is needed (up to 80 characters).")
        if category and len(category) > 40:
            raise StoreError("Category names are at most 40 characters.")
        if notes and len(notes) > 300:
            raise StoreError("Notes are at most 300 characters.")

    def add_log_entry(self, entry_date: date, amount_cents: int, vendor: str, category: str | None = None,
                      notes: str | None = None, *, day_known: bool = True, sheet_key: str | None = None,
                      bill_id: int | None = None) -> int:
        """amount_cents: negative = money out. day_known False: a monthly entry (dated the 1st)."""
        self._check_log(entry_date, amount_cents, vendor, category, notes)
        if not day_known:
            entry_date = entry_date.replace(day=1)
        now = _now()
        self.set_setting("log_started", self.setting("log_started") or date.today().isoformat())
        with self.conn:
            try:
                cur = self.conn.execute(
                    "INSERT INTO log_entries (entry_date, day_known, amount_cents, vendor, category, notes, sheet_key, "
                    "bill_id, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (entry_date.isoformat(), int(day_known), amount_cents, vendor.strip(), (category or "").strip() or None,
                     (notes or "").strip() or None, sheet_key, bill_id, now, now))
            except sqlite3.IntegrityError:
                raise StoreError("That spreadsheet row is already in Checksum.")
        return cur.lastrowid

    def update_log_entry(self, entry_id: int, entry_date: date, amount_cents: int, vendor: str,
                         category: str | None = None, notes: str | None = None, *, day_known: bool = True) -> None:
        if self.log_entry(entry_id) is None:
            raise StoreError("No such entry.")
        self._check_log(entry_date, amount_cents, vendor, category, notes)
        if not day_known:
            entry_date = entry_date.replace(day=1)
        with self.conn:
            self.conn.execute("UPDATE log_entries SET entry_date=?, day_known=?, amount_cents=?, vendor=?, category=?, "
                              "notes=?, updated_at=? WHERE id=?",
                              (entry_date.isoformat(), int(day_known), amount_cents, vendor.strip(),
                               (category or "").strip() or None, (notes or "").strip() or None, _now(), entry_id))

    def delete_log_entry(self, entry_id: int) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM log_entries WHERE id=?", (entry_id,))

    def brought_in_keys(self) -> set[str]:
        return {r[0] for r in self.conn.execute("SELECT sheet_key FROM log_entries WHERE sheet_key IS NOT NULL")}

    def link_sheet_row(self, entry_id: int, sheet_key: str) -> None:
        """Mark a spreadsheet row as the same purchase as an existing Checksum entry, so it isn't counted twice."""
        if self.log_entry(entry_id) is None:
            raise StoreError("No such entry.")
        with self.conn:
            try:
                self.conn.execute("UPDATE log_entries SET sheet_key=?, updated_at=? WHERE id=? AND sheet_key IS NULL",
                                  (sheet_key, _now(), entry_id))
            except sqlite3.IntegrityError:
                raise StoreError("That spreadsheet row is already in Checksum.")

    def inbox(self) -> list[sqlite3.Row]:
        """Synced spreadsheet rows dated since you started logging in Checksum, not brought in (or matched) yet."""
        started = self.setting("log_started")
        if not started:
            return []
        brought_in = self.brought_in_keys()
        return [r for r in self.conn.execute("SELECT * FROM sheet_entries WHERE entry_date >= ? ORDER BY entry_date, tab, "
                                             "row_number", (started,))
                if f"{r['tab']}|{r['row_hash']}" not in brought_in]

    # ---- vendor names ----
    def vendor_merges(self) -> list[sqlite3.Row]:
        return list(self.conn.execute("SELECT * FROM vendor_merges ORDER BY vendor COLLATE NOCASE"))

    def vendor_namer(self):
        """A function: a vendor as typed -> the name it's counted under (your merges, followed through chains)."""
        from .categories import label_key

        merges = {r["vendor_key"]: r["target"] for r in self.conn.execute("SELECT * FROM vendor_merges")}

        def name(vendor: str) -> str:
            v, seen = vendor, set()
            while True:
                key = label_key(v)
                target = merges.get(key)
                if not target or key in seen:
                    return v
                seen.add(key)
                v = target
        return name

    def set_vendor_merge(self, vendor: str, target: str | None, *, keep: bool = False) -> int:
        """Merge vendor (every spelling of it) into target, keep it separate (keep=True), or undo either (target None,
        keep False). Returns how many Checksum entries and bills were renamed."""
        from .categories import label_key

        vendor, target = (vendor or "").strip(), (target or "").strip() or None
        key = label_key(vendor)
        if not key:
            raise StoreError("Which vendor?")
        if target and label_key(target) == key:
            raise StoreError("That's the same vendor.")
        if target and len(target) > 80:
            raise StoreError("Vendor names are at most 80 characters.")
        with self.conn:
            if target is None and not keep:
                self.conn.execute("DELETE FROM vendor_merges WHERE vendor_key=?", (key,))
                return 0
            self.conn.execute("""INSERT INTO vendor_merges (vendor_key, vendor, target, set_at) VALUES (?,?,?,?)
                                 ON CONFLICT (vendor_key) DO UPDATE SET vendor=excluded.vendor, target=excluded.target,
                                 set_at=excluded.set_at""", (key, vendor, target, _now()))
            if not target:
                return 0
            name, renamed = self.vendor_namer(), 0
            for table in ("log_entries", "bills"):
                for r in self.conn.execute(f"SELECT id, vendor FROM {table}").fetchall():
                    if label_key(r["vendor"]) == key:
                        self.conn.execute(f"UPDATE {table} SET vendor=? WHERE id=?", (name(r["vendor"]), r["id"]))
                        renamed += 1
            return renamed

    def vendor_counts(self):
        """Every vendor spelling you've typed (in Checksum and the spreadsheet) -> how many entries use it."""
        from collections import Counter

        return Counter(r[0].strip() for r in self.conn.execute(
            "SELECT vendor FROM log_entries UNION ALL SELECT vendor FROM sheet_entries") if r[0] and r[0].strip())

    # ---- monthly bills ----
    def add_bill(self, vendor: str, category: str | None, amount_cents: int, day: int | None, started: str) -> int:
        """A monthly bill, due from the month started ('YYYY-MM'). day None: no exact day."""
        self._check_log(date.fromisoformat(started + "-01"), amount_cents, vendor, category, None)
        if day is not None and not 1 <= day <= 31:
            raise StoreError("A bill's day is 1 to 31.")
        with self.conn:
            return self.conn.execute(
                "INSERT INTO bills (vendor, category, amount_cents, day, started, created_at) VALUES (?,?,?,?,?,?)",
                (vendor.strip(), (category or "").strip() or None, amount_cents, day, started, _now())).lastrowid

    def bills(self) -> list[dict]:
        """Every bill, with its current vendor/category/amount/day: from the latest month's entry once one is logged
        (so editing that entry updates the bill), else as it was set up. logged: the months it has an entry for."""
        out = []
        for b in self.conn.execute("SELECT * FROM bills ORDER BY id"):
            b = dict(b)
            entries = self.conn.execute("SELECT * FROM log_entries WHERE bill_id=? ORDER BY entry_date",
                                        (b["id"],)).fetchall()
            b["logged"] = {e["entry_date"][:7] for e in entries}
            if entries:
                e = entries[-1]
                b.update(vendor=e["vendor"], category=e["category"], amount_cents=e["amount_cents"],
                         day=int(e["entry_date"][8:]) if e["day_known"] else None)
            out.append(b)
        return out

    def stop_bill(self, bill_id: int, month: str | None) -> None:
        """Not due from month on ('YYYY-MM'); None: due again. Entries already logged stay."""
        with self.conn:
            self.conn.execute("UPDATE bills SET stopped=? WHERE id=?", (month, bill_id))

    def setting(self, key: str) -> str | None:
        r = self.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return r[0] if r else None

    def set_setting(self, key: str, value: str | None) -> None:
        with self.conn:
            if value is None:
                self.conn.execute("DELETE FROM settings WHERE key=?", (key,))
            else:
                self.conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET "
                                  "value=excluded.value", (key, value))

    # ---- buckets ----

    def buckets(self) -> list[sqlite3.Row]:
        return list(self.conn.execute("SELECT * FROM buckets ORDER BY position, id"))

    def add_bucket(self, name: str, color: str) -> None:
        name = (name or "").strip()
        if not name or len(name) > 30:
            raise StoreError("Bucket names are 1 to 30 characters.")
        if color not in BUCKET_COLORS:
            raise StoreError("Unknown color.")
        pos = self.conn.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM buckets").fetchone()[0]
        try:
            with self.conn:
                self.conn.execute("INSERT INTO buckets (name, color, position, created_at) VALUES (?,?,?,?)",
                                  (name, color, pos, _now()))
        except sqlite3.IntegrityError:
            raise StoreError(f"There's already a bucket named {name!r}.")

    def update_bucket(self, bucket_id: int, *, name: str | None = None, color: str | None = None) -> None:
        cur = self.conn.execute("SELECT * FROM buckets WHERE id=?", (bucket_id,)).fetchone()
        if cur is None:
            raise StoreError("Unknown bucket.")
        name = cur["name"] if name is None else name.strip()
        color = cur["color"] if color is None else color
        if not name or len(name) > 30:
            raise StoreError("Bucket names are 1 to 30 characters.")
        if color not in BUCKET_COLORS:
            raise StoreError("Unknown color.")
        try:
            with self.conn:
                self.conn.execute("UPDATE buckets SET name=?, color=? WHERE id=?", (name, color, bucket_id))
        except sqlite3.IntegrityError:
            raise StoreError(f"There's already a bucket named {name!r}.")

    def delete_bucket(self, bucket_id: int) -> None:
        """Its categories go back to no bucket."""
        with self.conn:
            self.conn.execute("PRAGMA foreign_keys = ON")
            self.conn.execute("DELETE FROM category_buckets WHERE bucket_id=?", (bucket_id,))
            self.conn.execute("DELETE FROM buckets WHERE id=?", (bucket_id,))

    def category_buckets(self) -> dict[str, int]:
        """Normalized category label -> bucket id."""
        return {r["label_key"]: r["bucket_id"] for r in self.conn.execute("SELECT * FROM category_buckets")}

    def set_category_bucket(self, category: str, bucket_id: int | None) -> None:
        from .categories import label_key

        key = label_key(category or "")
        if not key or len(category) > 60:
            raise StoreError("Unknown category.")
        with self.conn:
            if bucket_id is None:
                self.conn.execute("DELETE FROM category_buckets WHERE label_key=?", (key,))
                return
            if self.conn.execute("SELECT 1 FROM buckets WHERE id=?", (bucket_id,)).fetchone() is None:
                raise StoreError("Unknown bucket.")
            self.conn.execute("""INSERT INTO category_buckets (label_key, label, bucket_id, set_at) VALUES (?,?,?,?)
                                 ON CONFLICT (label_key) DO UPDATE SET label=excluded.label, bucket_id=excluded.bucket_id,
                                 set_at=excluded.set_at""", (key, category.strip(), bucket_id, _now()))

    def category_merges(self) -> list[sqlite3.Row]:
        return list(self.conn.execute("SELECT * FROM category_merges ORDER BY label COLLATE NOCASE"))

    def set_category_merge(self, label: str, target: str | None, *, keep: bool = False) -> None:
        """Merge `label` (every spelling of it) into `target`, keep it separate (keep=True), or forget the decision
        (no target, keep False)."""
        from .categories import label_key

        label, target = (label or "").strip(), (target or "").strip()
        key = label_key(label)
        if not key or len(label) > 60:
            raise StoreError("Unknown category.")
        if len(target) > 40:
            raise StoreError("Category names are at most 40 characters.")
        if target and label_key(target) == key and not keep:
            raise StoreError(f"{label!r} and {target!r} are already the same category.")
        with self.conn:
            if not target and not keep:
                self.conn.execute("DELETE FROM category_merges WHERE label_key=?", (key,))
                return
            self.conn.execute("""INSERT INTO category_merges (label_key, label, target, set_at) VALUES (?,?,?,?)
                                 ON CONFLICT (label_key) DO UPDATE SET label=excluded.label, target=excluded.target,
                                 set_at=excluded.set_at""", (key, label, None if keep else target, _now()))

    def txn_categories(self) -> dict[tuple[int, str], str]:
        return {(r["account_id"], r["row_hash"]): r["category"] for r in self.conn.execute("SELECT * FROM txn_categories")}

    def set_txn_category(self, txn_id: int, category: str | None) -> None:
        """A category for one transaction (empty removes it)."""
        category = (category or "").strip()
        r = self.conn.execute("SELECT account_id, row_hash FROM bank_txns WHERE id=?", (txn_id,)).fetchone()
        if r is None:
            raise StoreError("Unknown transaction.")
        if len(category) > 40:
            raise StoreError("Category names are at most 40 characters.")
        with self.conn:
            if not category:
                self.conn.execute("DELETE FROM txn_categories WHERE account_id=? AND row_hash=?",
                                  (r["account_id"], r["row_hash"]))
            else:
                self.conn.execute("""INSERT INTO txn_categories (account_id, row_hash, category, set_at) VALUES (?,?,?,?)
                                     ON CONFLICT (account_id, row_hash) DO UPDATE SET category=excluded.category,
                                     set_at=excluded.set_at""", (r["account_id"], r["row_hash"], category, _now()))

    def recurring_names(self) -> list[tuple[str, int | None, str]]:
        return [(r["merchant"], r["anchor_cents"], r["name"]) for r in self.conn.execute("SELECT * FROM recurring_names")]

    def set_recurring_name(self, merchant: str, anchor_cents: int | None, name: str | None) -> None:
        """Name a recurring charge (an empty name removes it). Replaces any name within 15% of the same amount."""
        merchant, name = (merchant or "").strip(), (name or "").strip()
        if not merchant or len(merchant) > 80:
            raise StoreError("Unknown merchant.")
        if len(name) > 60:
            raise StoreError("Names are at most 60 characters.")
        if anchor_cents is not None and anchor_cents <= 0:
            raise StoreError("Unknown amount.")
        with self.conn:
            for r in self.conn.execute("SELECT * FROM recurring_names WHERE merchant=?", (merchant,)).fetchall():
                a = r["anchor_cents"]
                if a is None or anchor_cents is None or abs(a - anchor_cents) <= 0.15 * a:
                    self.conn.execute("DELETE FROM recurring_names WHERE id=?", (r["id"],))
            if name:
                self.conn.execute("INSERT INTO recurring_names (merchant, anchor_cents, name, set_at) VALUES (?,?,?,?)",
                                  (merchant, anchor_cents, name, _now()))

    def analysis_ready(self) -> bool:
        return self.conn.execute("SELECT 1 FROM bank_txns LIMIT 1").fetchone() is not None

    def merchant_categories(self) -> dict[str, str]:
        return {r["merchant"]: r["category"] for r in self.conn.execute("SELECT * FROM merchant_categories")}

    def set_merchant_category(self, merchant: str, category: str | None) -> None:
        merchant, category = (merchant or "").strip(), (category or "").strip()
        if not merchant or len(merchant) > 80:
            raise StoreError("Unknown merchant.")
        with self.conn:
            self.conn.execute("DELETE FROM merchant_merges WHERE merchant=? AND kind='category'", (merchant,))  # decided
            if not category:
                self.conn.execute("DELETE FROM merchant_categories WHERE merchant=?", (merchant,))
            elif len(category) > 40:
                raise StoreError("Category names are at most 40 characters.")
            else:
                self.conn.execute("""INSERT INTO merchant_categories (merchant, category, set_at) VALUES (?,?,?)
                                     ON CONFLICT (merchant) DO UPDATE SET category=excluded.category, set_at=excluded.set_at""",
                                  (merchant, category, _now()))

    def merchant_merges(self) -> list[sqlite3.Row]:
        """Conflicts left when merchant names were merged (schema v9): which category or name won, and which lost."""
        return list(self.conn.execute("SELECT * FROM merchant_merges ORDER BY merchant, kind, id"))

    def resolve_merchant_merge(self, merge_id: int, use_dropped: bool) -> None:
        """Accept a merge's winner, or (categories only) switch the merchant to the category that lost."""
        r = self.conn.execute("SELECT * FROM merchant_merges WHERE id=?", (merge_id,)).fetchone()
        if r is None:
            raise StoreError("That merge was already reviewed.")
        if use_dropped:
            if r["kind"] != "category":
                raise StoreError("Rename the recurring charge on the Trends page instead.")
            self.set_merchant_category(r["merchant"], r["dropped"])  # also clears this merchant's notes
        with self.conn:
            self.conn.execute("DELETE FROM merchant_merges WHERE id=?", (merge_id,))

    def insight_decisions(self, today: date | None = None) -> dict[str, sqlite3.Row]:
        """Decisions still in force (a snooze ends on its date)."""
        today = (today or date.today()).isoformat()
        return {r["fingerprint"]: r for r in self.conn.execute(
            "SELECT * FROM insight_reviews WHERE decision='dismissed' OR until > ?", (today,))}

    def decide_insight(self, fingerprint: str, decision: str, summary: str, today: date | None = None) -> None:
        if decision == "reopen":
            with self.conn:
                self.conn.execute("DELETE FROM insight_reviews WHERE fingerprint=?", (fingerprint,))
            return
        if decision not in ("dismissed", "snoozed"):
            raise StoreError("Decision must be dismissed, snoozed or reopen.")
        until = ((today or date.today()) + timedelta(days=30)).isoformat() if decision == "snoozed" else None
        with self.conn:
            self.conn.execute("""INSERT INTO insight_reviews (fingerprint, decision, until, summary, decided_at)
                                 VALUES (?,?,?,?,?) ON CONFLICT (fingerprint) DO UPDATE SET decision=excluded.decision,
                                 until=excluded.until, summary=excluded.summary, decided_at=excluded.decided_at""",
                              (fingerprint, decision, until, summary[:300], _now()))

    # ---- overview ----

    def latest_statements(self) -> list[sqlite3.Row]:
        """Each account's most recent statement (accounts with none are left out)."""
        return self.conn.execute("""
            SELECT s.*, a.name AS account_name, a.kind, a.owner FROM statements s JOIN accounts a ON a.id = s.account_id
            WHERE s.period_end = (SELECT MAX(period_end) FROM statements s2 WHERE s2.account_id = s.account_id)
            ORDER BY a.kind, a.name""").fetchall()

    def continuity_problems(self) -> list[dict]:
        """Between each account's consecutive statements: a gap (a statement may be missing) or a closing balance that
        doesn't carry over into the next opening balance. A gap the balance carries across unchanged isn't reported:
        nothing happened in it, and banks often issue no statement for such a period."""
        out = []
        for acct in self.accounts():
            rows = self.conn.execute("SELECT * FROM statements WHERE account_id=? ORDER BY period_start",
                                     (acct.id,)).fetchall()
            for prev, nxt in zip(rows, rows[1:]):
                gap = (date.fromisoformat(nxt["period_start"]) - date.fromisoformat(prev["period_end"])).days
                if gap > CONTIGUOUS_MAX_DAYS and prev["closing_cents"] != nxt["opening_cents"]:
                    out.append(dict(account=acct, kind="gap", start=prev["period_end"], end=nxt["period_start"]))
                elif gap > 0 and prev["closing_cents"] != nxt["opening_cents"]:
                    out.append(dict(account=acct, kind="balance", start=prev["period_end"], end=nxt["period_start"],
                                    closing=prev["closing_cents"], opening=nxt["opening_cents"]))
        return out

    # ---- review: one month across all accounts ----

    def months(self) -> list[str]:
        """'YYYY-MM' months that have imported transactions or statement ends, newest first."""
        rows = self.conn.execute("""SELECT substr(posted, 1, 7) AS m FROM bank_txns
                                    UNION SELECT substr(period_end, 1, 7) FROM statements ORDER BY m DESC""")
        return [r["m"] for r in rows]

    def month_statements(self, first: date, last: date) -> list[sqlite3.Row]:
        """Statements whose period ends in [first, last], with their money in/out."""
        return self.conn.execute("""
            SELECT s.*, a.name AS account_name, a.kind,
                   COALESCE(SUM(CASE WHEN t.amount_cents > 0 THEN t.amount_cents END), 0) AS money_in,
                   -COALESCE(SUM(CASE WHEN t.amount_cents < 0 THEN t.amount_cents END), 0) AS money_out
            FROM statements s JOIN accounts a ON a.id = s.account_id
            LEFT JOIN bank_txns t ON t.statement_id = s.id
            WHERE s.period_end BETWEEN ? AND ?
            GROUP BY s.id ORDER BY a.name, s.period_end""", (first.isoformat(), last.isoformat())).fetchall()

    def month_transactions(self, first: date, last: date, account_id: int | None = None,
                           search: str | None = None) -> list[sqlite3.Row]:
        sql = ["""SELECT t.*, a.name AS account_name FROM bank_txns t JOIN accounts a ON a.id = t.account_id
                  WHERE t.posted BETWEEN ? AND ?"""]
        args: list = [first.isoformat(), last.isoformat()]
        if account_id is not None:
            sql.append("AND t.account_id = ?")
            args.append(account_id)
        if search:
            sql.append("AND t.description LIKE ? ESCAPE '\\' COLLATE NOCASE")
            args.append("%" + re.sub(r"([%_\\])", r"\\\1", search) + "%")
        sql.append("ORDER BY t.posted, a.name, t.id")
        return self.conn.execute(" ".join(sql), args).fetchall()

    def delete_statement(self, statement_id: int) -> bool:
        with self.conn:
            return self.conn.execute("DELETE FROM statements WHERE id=?", (statement_id,)).rowcount > 0

    # ---------- spending-log (sheet) side ----------

    def tab_content_hash(self, tab: str) -> str | None:
        r = self.conn.execute("SELECT content_hash FROM sheet_tabs WHERE tab=?", (tab,)).fetchone()
        return r["content_hash"] if r else None

    def replace_sheet_tab(self, tab: str, year: int, month: int, rows_read: int, entries: list[SheetEntry],
                          problems: list[SheetProblem], content_hash: str) -> None:
        errors = sum(p.severity == "error" for p in problems)
        with self.conn:
            self.conn.execute("DELETE FROM sheet_tabs WHERE tab=?", (tab,))  # cascades entries + problems
            self.conn.execute(
                "INSERT INTO sheet_tabs (tab, year, month, rows_read, entries, errors, warnings, content_hash, synced_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (tab, year, month, rows_read, len(entries), errors, len(problems) - errors, content_hash, _now()))
            self.conn.executemany(
                "INSERT INTO sheet_entries (tab,row_number,entry_date,amount_cents,vendor,category,notes,raw,row_hash,"
                "day_known) VALUES (?,?,?,?,?,?,?,?,?,?)",
                [(tab, e.row_number, e.entry_date.isoformat(), e.amount_cents, e.vendor, e.category, e.notes,
                  json.dumps(e.raw), e.row_hash, int(e.day_known)) for e in entries])
            self.conn.executemany(
                "INSERT INTO sheet_problems (tab,row_number,severity,message,raw,fingerprint) VALUES (?,?,?,?,?,?)",
                [(tab, p.row_number, p.severity, p.message, json.dumps(p.raw), fp)
                 for p, fp in zip(problems, problem_fingerprints(tab, problems))])

    def sheet_tabs(self) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM sheet_tabs ORDER BY year DESC, month DESC, tab").fetchall()

    def sheet_tab(self, tab: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM sheet_tabs WHERE tab=?", (tab,)).fetchone()

    def sheet_entries(self, tab: str) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM sheet_entries WHERE tab=? ORDER BY row_number", (tab,)).fetchall()

    def sheet_problems(self, tab: str | None = None, limit: int = 200) -> list[sqlite3.Row]:
        q, args = "SELECT * FROM sheet_problems", []
        if tab is not None:
            q, args = q + " WHERE tab=?", [tab]
        return self.conn.execute(q + " ORDER BY severity, tab, row_number LIMIT ?", (*args, limit)).fetchall()

    # ---- reviewing spending-log problems ----

    def sheet_issues(self, status: str = "open", tab: str | None = None) -> list[sqlite3.Row]:
        """Problems with their review decision. status: open (undecided), confirmed (needs fixing), dismissed, all."""
        sql = ["""SELECT p.*, r.decision, r.note, r.decided_at FROM sheet_problems p
                  LEFT JOIN sheet_reviews r ON r.fingerprint = p.fingerprint WHERE 1=1"""]
        args: list = []
        if status == "open":
            sql.append("AND r.decision IS NULL")
        elif status in ("confirmed", "dismissed"):
            sql.append("AND r.decision = ?")
            args.append(status)
        if tab is not None:
            sql.append("AND p.tab = ?")
            args.append(tab)
        sql.append("ORDER BY p.severity, p.tab, p.row_number")
        return self.conn.execute(" ".join(sql), args).fetchall()

    def issue_counts(self, after: date | None = None) -> dict[str, int]:
        """Spreadsheet-row problems by review status. With after, only those in months that end after it: months the
        statements don't fully cover yet, where the spreadsheet is still the best record."""
        rows = self.conn.execute("""SELECT COALESCE(r.decision, 'open') AS status, COUNT(*) AS n FROM sheet_problems p
                                    JOIN sheet_tabs t ON t.tab = p.tab
                                    LEFT JOIN sheet_reviews r ON r.fingerprint = p.fingerprint
                                    WHERE ? IS NULL OR date(printf('%04d-%02d-01', t.year, t.month), '+1 month', '-1 day') > ?
                                    GROUP BY 1""", (after and after.isoformat(),) * 2)
        counts = {s: 0 for s in ISSUE_STATUSES}
        counts.update({r["status"]: r["n"] for r in rows})
        return counts

    def fixed_issues(self) -> list[sqlite3.Row]:
        """Problems you marked "needs fixing" that no longer appear: fixed in the sheet since."""
        return self.conn.execute("""SELECT * FROM sheet_reviews r WHERE decision = 'confirmed' AND NOT EXISTS
                                    (SELECT 1 FROM sheet_problems p WHERE p.fingerprint = r.fingerprint)
                                    ORDER BY decided_at DESC""").fetchall()

    def review_issue(self, fingerprint: str, decision: str, note: str | None = None) -> None:
        """decision: dismissed ("not an issue"), confirmed ("needs fixing"), or reopen (forget the decision)."""
        if decision == "reopen":
            with self.conn:
                self.conn.execute("DELETE FROM sheet_reviews WHERE fingerprint=?", (fingerprint,))
            return
        if decision not in ("dismissed", "confirmed"):
            raise StoreError("Decision must be dismissed, confirmed or reopen.")
        p = self.conn.execute("SELECT * FROM sheet_problems WHERE fingerprint=?", (fingerprint,)).fetchone()
        if p is None:
            raise StoreError("That problem no longer exists (the sheet changed since this page was loaded).")
        note = (note or "").strip()[:500] or None
        summary = f"{p['tab']} row {p['row_number']}: {p['message']}"
        with self.conn:
            self.conn.execute("""INSERT INTO sheet_reviews (fingerprint, decision, note, tab, summary, decided_at)
                                 VALUES (?,?,?,?,?,?) ON CONFLICT (fingerprint) DO UPDATE SET
                                 decision=excluded.decision, note=excluded.note, summary=excluded.summary,
                                 decided_at=excluded.decided_at""",
                              (fingerprint, decision, note, p["tab"], summary, _now()))

    def sheet_entry(self, tab: str, row_number: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM sheet_entries WHERE tab=? AND row_number=?",
                                 (tab, row_number)).fetchone()

    def bank_matches(self, amount_cents: int, around: date, days: int = 4) -> list[sqlite3.Row]:
        """Imported bank/card transactions with exactly this amount within `days` of `around`."""
        lo, hi = (around - timedelta(days=days)).isoformat(), (around + timedelta(days=days)).isoformat()
        return self.conn.execute("""SELECT t.*, a.name AS account_name FROM bank_txns t JOIN accounts a ON a.id = t.account_id
                                    WHERE t.amount_cents = ? AND t.posted BETWEEN ? AND ? ORDER BY t.posted""",
                                 (amount_cents, lo, hi)).fetchall()

    def record_sync(self, source: str, ok: bool, summary: dict) -> None:
        with self.conn:
            self.conn.execute("INSERT INTO sheet_syncs (source, finished_at, ok, summary) VALUES (?,?,?,?)",
                              (source, _now(), int(ok), json.dumps(summary)))

    def last_sync(self) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM sheet_syncs ORDER BY id DESC LIMIT 1").fetchone()
