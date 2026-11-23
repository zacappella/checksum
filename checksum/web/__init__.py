"""Local-only web UI (Flask, server-rendered, no JavaScript, no external requests).

Security model (this app shows financial data):
  * binds to 127.0.0.1 only;
  * a random access token (in the URL once, then a SameSite=Strict session cookie), kept with its session key in the
    private data folder so restarts keep the same URL; `serve --new-token` replaces both;
  * Host-header allow-list (blocks DNS rebinding) and Origin check on unsafe methods;
  * CSRF token on every POST;
  * strict Content-Security-Policy (no scripts at all), no-store caching, no cross-origin referrers;
  * uploads are validated, size-limited, written to a private temp dir, analyzed, and deleted. Nothing is persisted
    until you import it; parsed statements wait in memory (15 minutes) for that.
"""
from __future__ import annotations

import calendar
import hmac
import json
import os
import re
import secrets
import sys
import tempfile
import threading
import time
import webbrowser
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, Response, abort, g, redirect, render_template, request, session, url_for

from ..bulk import import_folder
from ..config import ConfigError, load_reconcile_rules, load_sheet_config, load_statements_folder
from ..institutions import ALL_CONFIGS, LOAD_ERRORS
from ..models import ParsedStatement
from ..money import fmt_cents
from ..paths import data_dir, ensure_private_dir
from ..reconcile import reconcile
from ..paths import db_path as default_db_path
from ..sheets import SourceError, build_source, sync_sheet
from ..store import (ISSUE_STATUSES, KINDS, OWNERS, AlreadyImported, ImportRejected, Store, StoreError,
                     suggest_account)
from .analysis import Analysis, analyze_pdf_file

PENDING_TTL = 15 * 60
SYNC_STALE_DAYS = 7
THEMES = ("system", "light", "dark")
THEME_COOKIE = "checksum_theme"  # the overview nudges you to sync the spending log after this long
PENDING_MAX = 10

ALLOWED_HOSTS = {"localhost", "127.0.0.1", "::1"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
CSP = ("default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self'; "
       "base-uri 'none'; frame-ancestors 'none'")


@dataclass
class Upload:
    """One analyzed upload, kept in memory only: its importable statements by part index, and what was imported."""
    analysis: Analysis
    filename: str
    stmts: dict[int, ParsedStatement]
    done: dict[int, tuple] = field(default_factory=dict)  # part -> (Account, ImportResult)


def create_app(token: str | None = None, *, max_mb: int = 25, db_path=None, source_factory=build_source,
               config_loader=load_sheet_config, secret_key: bytes | None = None,
               folder_default=load_statements_folder, rules_loader=load_reconcile_rules) -> Flask:
    app = Flask(__name__)
    pending: dict[str, tuple] = {}  # parsed statements awaiting "Import"; memory only, never written to disk
    pending_lock = threading.Lock()
    app.config.update(
        SECRET_KEY=secret_key or secrets.token_bytes(32),  # serve passes the stored key; tests get a fresh one
        MAX_CONTENT_LENGTH=max_mb * 1024 * 1024,
        SESSION_COOKIE_NAME="checksum_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
    )
    app.jinja_env.filters["money"] = fmt_cents
    app.jinja_env.filters["pct"] = lambda n: f"{n:,}"
    app.jinja_env.filters["flow"] = lambda c: ("+" if c > 0 else "") + fmt_cents(c)

    @app.before_request
    def guard():
        host = urlsplit("//" + request.host).hostname
        if host not in ALLOWED_HOSTS:
            abort(400, "Unexpected Host header.")
        if request.method not in SAFE_METHODS:
            origin = request.headers.get("Origin")
            if origin and urlsplit(origin).netloc != request.host:
                abort(403, "Cross-origin request refused.")
        if token:
            supplied = request.args.get("token")
            if supplied is not None and hmac.compare_digest(supplied, token):
                session.clear()
                session["auth"] = True
                session["csrf"] = secrets.token_urlsafe(32)
                return redirect(request.path)  # drop the token from the URL
            if not session.get("auth"):
                return Response("Forbidden: open the URL printed by `python -m checksum serve` (it contains the "
                                "access token).\n", 403, mimetype="text/plain")
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(32)
        if request.method == "POST":
            if not hmac.compare_digest(request.form.get("csrf_token", ""), session["csrf"]):
                abort(403, "Security check failed. Reload the page and try again.")

    @app.after_request
    def headers(resp):
        resp.headers["Content-Security-Policy"] = CSP
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["Pragma"] = "no-cache"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "same-origin"  # "no-referrer" makes browsers send Origin: null on POSTs
        resp.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        return resp

    @app.context_processor
    def inject():
        theme = request.cookies.get(THEME_COOKIE)
        # Where the theme switch returns you: this page if it can be reloaded with GET, else the overview.
        back = request.full_path.rstrip("?") if request.method == "GET" else "/"
        return {"csrf_token": session.get("csrf", ""), "max_mb": max_mb,
                "theme": theme if theme in THEMES else "system", "theme_back": back}

    @app.post("/theme")
    def set_theme():
        theme = request.form.get("theme", "")
        if theme not in THEMES:
            abort(400, "Unknown theme.")
        back = request.form.get("next", "/")
        if not back.startswith("/") or back.startswith("//") or "\\" in back:
            back = "/"  # same-site paths only: never an open redirect
        resp = redirect(back)
        resp.set_cookie(THEME_COOKIE, theme, max_age=365 * 24 * 3600, path="/", samesite="Strict", httponly=True)
        return resp

    def error_page(message: str, code: int):
        return render_template("error.html", message=message, code=code), code

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    def handled(e):
        return error_page(getattr(e, "description", "Error"), e.code)

    @app.errorhandler(413)
    def too_large(_):
        return error_page(f"That file is larger than the {max_mb} MB limit.", 413)

    def run_reconcile():
        """(results by month, decisions, config error). Cheap: a few hundred rows, recomputed per request."""
        st = store()
        try:
            rules, err = rules_loader(), None
        except ConfigError as e:
            rules, err = None, str(e)
        sheet, bank, months = st.recon_inputs()
        return reconcile(sheet, bank, months, rules), st.recon_decisions(), err

    @app.get("/reconcile")
    def reconcile_page():
        results, decisions, rules_error = run_reconcile()
        months = sorted(results, reverse=True)
        month = request.args.get("month") or (months[0] if months else "")
        if months and month not in results:
            abort(404, "No synced spending-log tab for that month.")
        status = request.args.get("status", "open")
        if status not in ISSUE_STATUSES + ("all",):
            abort(400, "Unknown status.")
        r = results.get(month)
        counts = {s: 0 for s in ISSUE_STATUSES}
        shown = []
        fixed = []
        if r is not None:
            for f in r.findings:
                d = decisions.get(f.fingerprint)
                st_ = d["decision"] if d else "open"
                counts[st_] += 1
                if status in ("all", st_):
                    shown.append((f, d))
            current = {f.fingerprint for f in r.findings}
            fixed = [d for d in decisions.values() if d["month"] == month and d["decision"] == "confirmed"
                     and d["fingerprint"] not in current]
        return render_template("reconcile.html", months=months, month=month, r=r, status=status, counts=counts,
                               shown=shown, fixed=fixed, rules_error=rules_error)

    @app.post("/reconcile/decide")
    def reconcile_decide():
        f = request.form
        month, fp = f.get("month", ""), f.get("fingerprint", "")
        results, _, _ = run_reconcile()
        finding = next((x for x in (results.get(month).findings if month in results else []) if x.fingerprint == fp), None)
        decision = f.get("decision", "")
        note = f.get("note")
        if decision == "other_account":  # one-click "paid from an account that isn't imported"
            decision, note = "dismissed", note or "Paid from an account that isn't imported."
        if finding is None and decision != "reopen":
            return error_page("That finding no longer exists (the data changed since this page was loaded).", 400)
        try:
            store().decide_finding(fp, decision, month, finding.summary if finding else "", note)
        except StoreError as e:
            return error_page(str(e), 400)
        back = f.get("status") if f.get("status") in ISSUE_STATUSES + ("all",) else "open"
        return redirect(url_for("reconcile_page", month=month, status=back) + f"#{f.get('next', '')}")

    @app.get("/")
    def overview():
        st = store()
        accounts, stats = st.accounts(), st.account_stats()
        tabs, last, counts = st.sheet_tabs(), st.last_sync(), st.issue_counts()
        try:
            sheet_cfg, sheet_error = config_loader(), None
        except ConfigError as e:
            sheet_cfg, sheet_error = None, str(e)

        attention = []  # (level, text, link, link text): what's waiting on you, most important first
        results, decisions, _ = run_reconcile()
        recon_open = 0
        for month in sorted(results, reverse=True):
            n = sum(f.fingerprint not in decisions for f in results[month].findings)
            recon_open += n
            if n:
                attention.append(("warn", f"{month}: {n} difference(s) between the spending log and your statements to review.",
                                  url_for("reconcile_page", month=month), "Reconcile"))
        if counts["open"]:
            attention.append(("warn", f"{counts['open']} spending-log row(s) to review.", url_for("sheet_issues"), "Review"))
        if counts["confirmed"]:
            attention.append(("warn", f"{counts['confirmed']} spending-log row(s) you marked as needing a fix in the sheet.",
                              url_for("sheet_issues", status="confirmed"), "See them"))
        for c in st.continuity_problems():
            a = c["account"]
            if c["kind"] == "gap":
                text = f"{a.name}: no statement covers {c['start']} to {c['end']}; one may be missing."
            else:
                text = (f"{a.name}: the {c['start']} closing balance ({fmt_cents(c['closing'])}) doesn't match the next "
                        f"opening balance ({fmt_cents(c['opening'])}).")
            attention.append(("warn", text, url_for("account_detail", account_id=a.id), "Account"))
        for a in accounts:
            if not stats[a.id]["statements"]:
                attention.append(("info", f"No statements imported for {a.name} yet.", url_for("import_folder_page"),
                                  "Import"))
        if sheet_error is None:
            if last is None:
                attention.append(("info", "The spending log has never been synced.", url_for("sheet"), "Sync"))
            elif not last["ok"]:
                attention.append(("bad", "The last spending-log sync failed.", url_for("sheet"), "Details"))
            else:
                age = (datetime.now(timezone.utc) - datetime.fromisoformat(last["finished_at"])).days
                if age >= SYNC_STALE_DAYS:
                    attention.append(("info", f"The spending log was last synced {age} days ago.", url_for("sheet"), "Sync"))

        steps = [  # getting started: shown until each is done
            ("Import your statements", any(s["statements"] for s in stats.values()), url_for("import_folder_page")),
            ("Set up the spending log (config.toml)", sheet_error is None, url_for("sheet")),
            ("Sync the spending log", bool(tabs), url_for("sheet")),
        ]
        months = st.months()
        tiles = dict(accounts=len(accounts), statements=sum(s["statements"] for s in stats.values()),
                     entries=sum(t["entries"] for t in tabs), review=recon_open + counts["open"])
        return render_template("overview.html", attention=attention, steps=steps, tiles=tiles,
                               setup_done=all(done for _, done, _ in steps), latest=st.latest_statements(),
                               month=months[0] if months else None, last=last, tabs=tabs, sheet_error=sheet_error,
                               sheet_ok=sheet_cfg is not None)

    @app.get("/check")
    def index():  # the old start page: checking one statement now lives on the Import page
        return redirect(url_for("import_folder_page") + "#single")

    def store() -> Store:
        if "store" not in g:
            g.store = Store(db_path or default_db_path())
        return g.store

    @app.teardown_appcontext
    def close_store(_exc):
        st = g.pop("store", None)
        if st is not None:
            st.close()

    def stash(upload: "Upload") -> str:
        now = time.time()
        with pending_lock:
            for k in [k for k, v in pending.items() if v[0] < now]:
                del pending[k]
            while len(pending) >= PENDING_MAX:
                del pending[min(pending, key=lambda k: pending[k][0])]
            pid = secrets.token_urlsafe(16)
            pending[pid] = (now + PENDING_TTL, upload)
            return pid

    def lookup(pid: str) -> "Upload | None":
        with pending_lock:
            item = pending.get(pid)
            return item[1] if item and item[0] >= time.time() else None

    def show_result(upload: "Upload", pid: str | None):
        accts = store().accounts() if pid else []
        by_kind = {k: [a for a in accts if a.kind == k] for k in KINDS}
        defaults = {i: suggest_account(accts, p.statement) for i, p in enumerate(upload.analysis.parts)}
        return render_template("result.html", a=upload.analysis, filename=upload.filename, pending_id=pid,
                               importable=upload.stmts, done=upload.done, accounts_by_kind=by_kind, defaults=defaults)

    @app.post("/import")
    def import_statement():
        f = request.files.get("statement")
        if f is None or not f.filename:
            return error_page("Choose a PDF file first.", 400)
        if b"%PDF-" not in f.stream.read(1024):
            return error_page("That file doesn't look like a PDF.", 400)
        f.stream.seek(0)
        with tempfile.TemporaryDirectory(prefix="checksum_") as d:  # private (0700) and always removed
            path = Path(d) / "upload.pdf"
            f.save(path)
            analysis = analyze_pdf_file(path)
        filename = os.path.basename(f.filename)[:120]
        ok = {i: p.statement for i, p in enumerate(analysis.parts)
              if analysis.status in ("ok", "mixed") and p.report.ok}
        upload = Upload(analysis, filename, ok)
        return show_result(upload, stash(upload) if ok else None)

    @app.route("/import-folder", methods=["GET", "POST"])
    def import_folder_page():
        f = request.form
        folder = (f.get("folder") or "").strip()
        if not folder:
            default = folder_default()
            folder = str(default) if default else ""
        owner = f.get("owner", "me") if f.get("owner") in OWNERS else "me"
        create = f.get("create") == "1" if request.method == "POST" else True
        ctx = dict(folder=folder, owner=owner, create=create, owners=OWNERS, results=None, error=None, applied=False)
        if request.method == "POST":
            action = f.get("action", "preview")
            try:
                ctx["results"] = import_folder(store(), Path(folder), create_owner=owner if create else None,
                                               dry_run=action != "import")
                ctx["applied"] = action == "import"
            except StoreError as e:
                ctx["error"] = str(e)
            if ctx["results"] is not None:
                order = ("imported", "would import", "would replace", "already imported", "rejected", "no account",
                         "unreadable")
                ctx["counts"] = [(s, n) for s in order if (n := sum(r.status == s for r in ctx["results"]))]
                ctx["pending"] = sum(r.status == "would import" for r in ctx["results"])
        return render_template("import_folder.html", configs=ALL_CONFIGS, load_errors=LOAD_ERRORS, **ctx), \
            (400 if ctx["error"] else 200)

    @app.get("/import/<pid>")
    def import_view(pid: str):
        upload = lookup(pid)
        if upload is None:
            return error_page("That analysis has expired (it is only kept in memory for 15 minutes). "
                              "Upload the statement again.", 400)
        return show_result(upload, pid)

    @app.post("/import/confirm")
    def import_confirm():
        pid = request.form.get("pending_id", "")
        upload = lookup(pid)
        if upload is None:
            return error_page("That analysis has expired (it is only kept in memory for 15 minutes). "
                              "Upload the statement again.", 400)
        try:
            part = int(request.form.get("part", "0"))
            account_id = int(request.form.get("account_id", ""))
        except ValueError:
            return error_page("Choose an account first.", 400)
        stmt = upload.stmts.get(part)
        if stmt is None:
            return error_page("That statement has already been imported or cannot be imported.", 400)
        replace = request.form.get("replace") == "1"
        common = dict(filename=upload.filename, pending_id=pid, part=part, more=len(upload.stmts) > 1)
        try:
            result = store().import_statement(account_id, stmt, replace=replace)
        except AlreadyImported as e:
            return render_template("import_done.html", error=str(e), can_replace=True, account_id=account_id,
                                   **common), 409
        except (ImportRejected, StoreError) as e:
            return render_template("import_done.html", error=str(e), **common), 400
        account = store().account(account_id)
        with pending_lock:
            upload.stmts.pop(part, None)
            upload.done[part] = (account, result)
            if not upload.stmts:
                pending.pop(pid, None)
        common["more"] = bool(upload.stmts)
        return render_template("import_done.html", result=result, stmt=stmt, account=account, **common)

    def known_institutions() -> list[str]:
        return sorted({c.institution for c in ALL_CONFIGS})

    @app.route("/accounts", methods=["GET", "POST"])
    def accounts():
        error = None
        if request.method == "POST":
            try:
                last4 = request.form.get("last4", "").strip() or None
                store().create_account(request.form.get("name", ""), request.form.get("institution", "").strip() or "Unknown",
                                       request.form.get("kind", ""), request.form.get("owner", ""), last4)
                return redirect(request.path)
            except StoreError as e:
                error = str(e)
        st = store()
        return render_template("accounts.html", accounts=st.accounts(), stats=st.account_stats(), error=error,
                               kinds=KINDS, owners=OWNERS, institutions=known_institutions()), (400 if error else 200)

    @app.get("/accounts/<int:account_id>")
    def account_detail(account_id: int, error: str | None = None, saved: bool = False):
        acct = store().account(account_id)
        if acct is None:
            abort(404, "No such account.")
        return render_template("account.html", account=acct, statements=store().statements(account_id),
                               kinds=KINDS, owners=OWNERS, institutions=known_institutions(), error=error,
                               saved=saved or request.args.get("saved") == "1"), (400 if error else 200)

    @app.post("/accounts/<int:account_id>/edit")
    def account_edit(account_id: int):
        if store().account(account_id) is None:
            abort(404, "No such account.")
        f = request.form
        try:
            store().update_account(account_id, name=f.get("name", ""), institution=f.get("institution", ""),
                                   kind=f.get("kind", ""), owner=f.get("owner", ""),
                                   last4=f.get("last4", "").strip() or None)
        except StoreError as e:
            return account_detail(account_id, error=str(e))
        return redirect(f"/accounts/{account_id}?saved=1")

    @app.get("/review")
    def review():
        st = store()
        months = st.months()
        month = request.args.get("month") or (months[0] if months else "")
        m = re.fullmatch(r"(\d{4})-(\d{2})", month)
        if month and not (m and 1 <= int(m.group(2)) <= 12):
            abort(400, "Month must look like 2026-07.")
        try:
            account_id = int(request.args["account"]) if request.args.get("account") else None
        except ValueError:
            abort(400, "Unknown account.")
        search = request.args.get("q", "").strip()[:100]
        statements, txns = [], []
        if m:
            y, mo = int(m.group(1)), int(m.group(2))
            first, last = date(y, mo, 1), date(y, mo, calendar.monthrange(y, mo)[1])
            statements = [s for s in st.month_statements(first, last) if account_id in (None, s["account_id"])]
            txns = st.month_transactions(first, last, account_id, search or None)
        return render_template("review.html", months=months, month=month, accounts=st.accounts(), account_id=account_id,
                               search=search, statements=statements, txns=txns,
                               money_in=sum(t["amount_cents"] for t in txns if t["amount_cents"] > 0),
                               money_out=-sum(t["amount_cents"] for t in txns if t["amount_cents"] < 0))

    @app.get("/statements/<int:statement_id>")
    def statement_detail(statement_id: int):
        st = store()
        row = st.statement(statement_id)
        if row is None:
            abort(404, "No such statement.")
        return render_template("statement.html", s=row, account=st.account(row["account_id"]),
                               txns=st.transactions(statement_id))

    @app.post("/statements/<int:statement_id>/delete")
    def statement_delete(statement_id: int):
        st = store()
        row = st.statement(statement_id)
        if row is None:
            abort(404, "No such statement.")
        st.delete_statement(statement_id)
        return redirect(f"/accounts/{row['account_id']}")

    def sheet_context(**extra):
        st = store()
        try:
            cfg = config_loader()
            config_error, source_kind = None, cfg.source
            source_where = str(cfg.csv_dir) if cfg.source == "csv" else None
        except ConfigError as e:
            config_error, source_kind, source_where = str(e), None, None
        return dict(tabs=st.sheet_tabs(), last=st.last_sync(), counts=st.issue_counts(),
                    config_error=config_error, source_kind=source_kind, source_where=source_where, **extra)

    @app.get("/sheet")
    def sheet():
        return render_template("sheet.html", **sheet_context(report=None, sync_error=None))

    @app.post("/sheet/sync")
    def sheet_sync():
        report = sync_error = None
        try:
            cfg = config_loader()
            report = sync_sheet(source_factory(cfg), store(), cfg, force=request.form.get("force") == "1")
        except (ConfigError, SourceError) as e:
            sync_error = str(e)
        return render_template("sheet.html", **sheet_context(report=report, sync_error=sync_error))

    def issue_context(p) -> dict:
        """What helps decide: the row as stored, the row it duplicates, and bank transactions with the same amount."""
        st = store()
        ctx = {"issue": p, "raw": json.loads(p["raw"]), "entry": None, "other": None, "matches": []}
        entry = st.sheet_entry(p["tab"], p["row_number"]) if p["row_number"] else None
        if entry is not None:
            ctx["entry"] = entry
            m = re.search(r"as row (\d+)", p["message"])
            if m:
                ctx["other"] = st.sheet_entry(p["tab"], int(m.group(1)))
            d = date.fromisoformat(entry["entry_date"])
            ctx["matches"] = (st.bank_matches(entry["amount_cents"], d) if entry["day_known"] else
                              st.bank_matches(entry["amount_cents"], d.replace(day=15), days=17))
        return ctx

    @app.get("/sheet/issues")
    def sheet_issues():
        status = request.args.get("status", "open")
        if status not in ISSUE_STATUSES + ("all",):
            abort(400, "Unknown status.")
        tab = request.args.get("tab") or None
        st = store()
        return render_template("issues.html", status=status, tab=tab, counts=st.issue_counts(),
                               issues=[issue_context(p) for p in st.sheet_issues(status, tab)],
                               fixed=st.fixed_issues(), tabs=[t["tab"] for t in st.sheet_tabs()])

    @app.post("/sheet/issues/decide")
    def sheet_issue_decide():
        f = request.form
        try:
            store().review_issue(f.get("fingerprint", ""), f.get("decision", ""), f.get("note"))
        except StoreError as e:
            return error_page(str(e), 400)
        back = f.get("status") if f.get("status") in ISSUE_STATUSES + ("all",) else "open"
        tab = f.get("tab") or None
        return redirect(url_for("sheet_issues", status=back, tab=tab) + f"#{f.get('next', '')}")

    @app.get("/sheet/tab")
    def sheet_tab():
        name = request.args.get("name", "")
        st = store()
        tab = st.sheet_tab(name)
        if tab is None:
            abort(404, "No such tab. Sync first.")
        return render_template("sheet_tab.html", tab=tab, entries=st.sheet_entries(name), problems=st.sheet_problems(name, limit=500))

    return app


# The access token and session key are kept in the private data folder (readable only by you), so restarting the
# server, or --reload restarting it on a code change, keeps the same URL and an open tab stays signed in.
# `serve --new-token` replaces them (signing out every open tab).
WEB_KEYS_FILE = "web-keys.json"


def load_web_keys(new: bool = False) -> tuple[str, bytes]:
    path = ensure_private_dir(data_dir()) / WEB_KEYS_FILE
    if not new:
        try:
            k = json.loads(path.read_text())
            token, secret = k["token"], bytes.fromhex(k["secret"])
            if len(token) >= 32 and len(secret) >= 32:
                os.chmod(path, 0o600)
                return token, secret
        except (OSError, ValueError, KeyError, TypeError):
            pass  # missing or damaged: make new ones
    token, secret = secrets.token_urlsafe(32), secrets.token_bytes(32)
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"token": token, "secret": secret.hex()}, f)
    os.replace(tmp, path)
    return token, secret


def _reload_watch_files() -> list[str]:
    """Templates and static files aren't imported modules, so the reloader must be told about them."""
    here = Path(__file__).parent
    return [str(f) for d in ("templates", "static") for f in sorted((here / d).rglob("*")) if f.is_file()]


def run_server(port: int = 8765, open_browser: bool = False, reload: bool = False, new_token: bool = False) -> int:
    from werkzeug.serving import is_running_from_reloader

    child = reload and is_running_from_reloader()
    token, secret = load_web_keys(new=new_token and not child)
    app = create_app(token, secret_key=secret)
    if not child:  # print (and maybe open the browser) once, not on every reload
        url = f"http://127.0.0.1:{port}/?token={token}"
        print("Checksum is running locally (127.0.0.1 only; Ctrl+C to stop).\n"
              f"Open this URL (it stays the same across restarts; an already-open tab just needs a refresh):\n  {url}")
        if new_token:
            print("New access token: tabs opened with the old one must use this URL.")
        if reload:
            print("Reloading on code changes (statements waiting for Import are lost on each reload).")
        if open_browser:
            threading.Timer(0.8, webbrowser.open, args=(url,)).start()
    try:
        app.run(host="127.0.0.1", port=port, debug=False, use_reloader=reload, threaded=True,
                extra_files=_reload_watch_files() if reload else None)
    except OSError as e:
        print(f"ERROR: could not start on port {port}: {e}", file=sys.stderr)
        return 1
    return 0
