"""Local-only web UI (Flask, server-rendered, no JavaScript, no external requests).

Security model (this app shows financial data):
  * binds to 127.0.0.1 only;
  * a random per-launch access token (in the URL once, then a SameSite=Strict session cookie);
  * Host-header allow-list (blocks DNS rebinding) and Origin check on unsafe methods;
  * CSRF token on every POST;
  * strict Content-Security-Policy (no scripts at all), no-store caching, no cross-origin referrers;
  * uploads are validated, size-limited, written to a private temp dir, analyzed, and deleted. Nothing is persisted
    until you import it; parsed statements wait in memory (15 minutes) for that.
"""
from __future__ import annotations

import hmac
import os
import secrets
import sys
import tempfile
import threading
import time
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, Response, abort, g, redirect, render_template, request, session

from ..config import ConfigError, load_sheet_config
from ..institutions import ALL_CONFIGS, LOAD_ERRORS
from ..models import ParsedStatement
from ..money import fmt_cents
from ..paths import db_path as default_db_path
from ..sheets import SourceError, build_source, sync_sheet
from ..store import KINDS, OWNERS, AlreadyImported, ImportRejected, Store, StoreError, suggest_account
from .analysis import Analysis, analyze_pdf_file

PENDING_TTL = 15 * 60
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
               config_loader=load_sheet_config, secret_key: bytes | None = None) -> Flask:
    app = Flask(__name__)
    pending: dict[str, tuple] = {}  # parsed statements awaiting "Import"; memory only, never written to disk
    pending_lock = threading.Lock()
    app.config.update(
        SECRET_KEY=secret_key or secrets.token_bytes(32),  # per process (per --reload run): sessions die with it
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
        return {"csrf_token": session.get("csrf", ""), "max_mb": max_mb}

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

    @app.get("/")
    def index():
        return render_template("index.html", configs=ALL_CONFIGS, load_errors=LOAD_ERRORS)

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
                               kinds=KINDS, owners=OWNERS), (400 if error else 200)

    @app.get("/accounts/<int:account_id>")
    def account_detail(account_id: int):
        acct = store().account(account_id)
        if acct is None:
            abort(404, "No such account.")
        return render_template("account.html", account=acct, statements=store().statements(account_id))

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
        except ConfigError as e:
            config_error, source_kind = str(e), None
        return dict(tabs=st.sheet_tabs(), last=st.last_sync(), problems=st.sheet_problems(limit=40),
                    config_error=config_error, source_kind=source_kind, **extra)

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

    @app.get("/sheet/tab")
    def sheet_tab():
        name = request.args.get("name", "")
        st = store()
        tab = st.sheet_tab(name)
        if tab is None:
            abort(404, "No such tab. Sync first.")
        return render_template("sheet_tab.html", tab=tab, entries=st.sheet_entries(name), problems=st.sheet_problems(name, limit=500))

    return app


# --reload: the reloader re-executes the command in a child process on every code change. The parent picks the
# token and session key once and hands them down here, so an open tab stays signed in across reloads.
_RELOAD_TOKEN_ENV = "CHECKSUM_RELOAD_TOKEN"
_RELOAD_SECRET_ENV = "CHECKSUM_RELOAD_SECRET"


def _reload_watch_files() -> list[str]:
    """Templates and static files aren't imported modules, so the reloader must be told about them."""
    here = Path(__file__).parent
    return [str(f) for d in ("templates", "static") for f in sorted((here / d).rglob("*")) if f.is_file()]


def run_server(port: int = 8765, open_browser: bool = True, reload: bool = False) -> int:
    from werkzeug.serving import is_running_from_reloader

    child = reload and is_running_from_reloader()
    if child:
        token = os.environ[_RELOAD_TOKEN_ENV]
        secret = bytes.fromhex(os.environ[_RELOAD_SECRET_ENV])
    else:
        token, secret = secrets.token_urlsafe(32), secrets.token_bytes(32)
        if reload:  # always overwritten here, never taken from the caller's environment
            os.environ[_RELOAD_TOKEN_ENV], os.environ[_RELOAD_SECRET_ENV] = token, secret.hex()
    app = create_app(token, secret_key=secret)
    if not child:  # print and open the browser once, not on every reload
        url = f"http://127.0.0.1:{port}/?token={token}"
        print("Checksum is running locally (127.0.0.1 only; Ctrl+C to stop).\n"
              f"Open this URL; it contains an access token valid for this run only:\n  {url}")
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
