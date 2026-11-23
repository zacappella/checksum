"""Local-only web UI (Flask, server-rendered, no JavaScript, no external requests).

Security model (this app shows financial data):
  * binds to 127.0.0.1 only;
  * a random per-launch access token (in the URL once, then a SameSite=Strict session cookie);
  * Host-header allow-list (blocks DNS rebinding) and Origin check on unsafe methods;
  * CSRF token on every POST;
  * strict Content-Security-Policy (no scripts at all), no-store caching, no referrers;
  * uploads are validated, size-limited, written to a private temp dir, analyzed, and deleted. Nothing is persisted.
"""
from __future__ import annotations

import hmac
import os
import secrets
import sys
import tempfile
import threading
import webbrowser
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, Response, abort, redirect, render_template, request, session

from ..institutions import ALL_CONFIGS, LOAD_ERRORS
from ..money import fmt_cents
from .analysis import analyze_pdf_file

ALLOWED_HOSTS = {"localhost", "127.0.0.1", "::1"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
CSP = ("default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self'; "
       "base-uri 'none'; frame-ancestors 'none'")


def create_app(token: str | None = None, *, max_mb: int = 25) -> Flask:
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=secrets.token_bytes(32),  # per process: sessions die with the server
        MAX_CONTENT_LENGTH=max_mb * 1024 * 1024,
        SESSION_COOKIE_NAME="checksum_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
    )
    app.jinja_env.filters["money"] = fmt_cents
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
        resp.headers["Referrer-Policy"] = "no-referrer"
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
        return render_template("result.html", a=analysis, filename=os.path.basename(f.filename)[:120])

    return app


def run_server(port: int = 8765, open_browser: bool = True) -> int:
    token = secrets.token_urlsafe(32)
    app = create_app(token)
    url = f"http://127.0.0.1:{port}/?token={token}"
    print("Checksum is running locally (127.0.0.1 only; Ctrl+C to stop).\n"
          f"Open this URL; it contains an access token valid for this run only:\n  {url}")
    if open_browser:
        threading.Timer(0.8, webbrowser.open, args=(url,)).start()
    try:
        app.run(host="127.0.0.1", port=port, debug=False, use_reloader=False, threaded=True)
    except OSError as e:
        print(f"ERROR: could not start on port {port}: {e}", file=sys.stderr)
        return 1
    return 0
