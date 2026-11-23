import io
import os
import re
import tempfile
import unittest
from unittest import mock

from reportlab.pdfgen import canvas

from checksum.web import create_app
from checksum.web.analysis import analyze_pdf_file
from tests.fixtures import (card_lines, checking_lines, render, titlecase_lines)

TOKEN = "test-token-123"


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = t.name
        env = mock.patch.dict(os.environ, {"CHECKSUM_HOME": os.path.join(self.tmp, "home")})  # never touch real data
        env.start()
        self.addCleanup(env.stop)
        self.db = os.path.join(self.tmp, "test.db")
        self.app = create_app(TOKEN, db_path=self.db)
        self.client = self.app.test_client()

    def login(self, client=None):
        c = client or self.client
        r = c.get(f"/?token={TOKEN}", follow_redirects=True)
        self.assertEqual(r.status_code, 200)
        return re.search(r'name="csrf_token" value="([^"]+)"', r.get_data(as_text=True)).group(1)

    def pdf(self, lines, name="s.pdf") -> bytes:
        path = os.path.join(self.tmp, name)
        render(lines, path)
        with open(path, "rb") as f:
            return f.read()

    def upload(self, data: bytes, filename="stmt.pdf", csrf=None, client=None, **kw):
        c = client or self.client
        csrf = csrf if csrf is not None else self.login(c)
        return c.post("/import", data={"csrf_token": csrf, "statement": (io.BytesIO(data), filename)},
                      content_type="multipart/form-data", **kw)


class TestAccessControl(Base):
    def test_no_token_is_forbidden(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 403)
        self.assertIn("access token", r.get_data(as_text=True))

    def test_wrong_token_is_forbidden(self):
        self.assertEqual(self.client.get("/?token=nope").status_code, 403)

    def test_correct_token_redirects_without_token_and_sets_session(self):
        r = self.client.get(f"/?token={TOKEN}")
        self.assertEqual(r.status_code, 302)
        self.assertNotIn("token", r.headers["Location"])
        self.assertEqual(self.client.get("/").status_code, 200)

    def test_cookie_is_httponly_and_samesite_strict(self):
        cookie = self.client.get(f"/?token={TOKEN}").headers.get("Set-Cookie", "")
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)

    def test_static_is_also_gated(self):
        self.assertEqual(self.client.get("/static/style.css").status_code, 403)
        self.login()
        with self.client.get("/static/style.css") as r:
            self.assertEqual(r.status_code, 200)

    def test_host_allow_list(self):
        self.login()
        # DNS-rebinding style request: valid session, hostile Host header -> 400 before anything else
        self.assertEqual(self.client.get("/", base_url="http://evil.example").status_code, 400)
        self.assertEqual(self.client.get(f"/?token={TOKEN}", base_url="http://evil.example").status_code, 400)
        # loopback names work (cookies are per-host, so authenticate on each)
        for url in ("http://localhost:8765", "http://127.0.0.1:9999", "http://[::1]:8765"):
            r = self.client.get(f"/?token={TOKEN}", base_url=url, follow_redirects=True)
            self.assertEqual(r.status_code, 200, url)

    def test_not_found_is_a_friendly_page(self):
        self.login()
        r = self.client.get("/nope")
        self.assertEqual(r.status_code, 404)
        self.assertIn("Something went wrong", r.get_data(as_text=True))


class TestCsrfAndOrigin(Base):
    def test_post_without_or_with_wrong_csrf_rejected(self):
        self.login()
        data = self.pdf(checking_lines())
        self.assertEqual(self.upload(data, csrf="").status_code, 403)
        self.assertEqual(self.upload(data, csrf="wrong").status_code, 403)

    def test_cross_origin_post_rejected_even_with_valid_csrf(self):
        csrf = self.login()
        r = self.upload(self.pdf(checking_lines()), csrf=csrf, headers={"Origin": "http://evil.example"})
        self.assertEqual(r.status_code, 403)

    def test_same_origin_post_allowed(self):
        csrf = self.login()
        r = self.upload(self.pdf(checking_lines()), csrf=csrf, headers={"Origin": "http://localhost"})
        self.assertEqual(r.status_code, 200)

    def test_unauthenticated_post_is_forbidden(self):
        r = self.client.post("/import", data={"csrf_token": "x"})
        self.assertEqual(r.status_code, 403)


class TestHeaders(Base):
    def test_security_headers(self):
        self.login()
        h = self.client.get("/").headers
        self.assertIn("default-src 'none'", h["Content-Security-Policy"])
        self.assertNotIn("script-src", h["Content-Security-Policy"])  # no scripts at all
        self.assertEqual(h["Cache-Control"], "no-store")
        self.assertEqual(h["X-Content-Type-Options"], "nosniff")
        self.assertEqual(h["X-Frame-Options"], "DENY")
        self.assertEqual(h["Referrer-Policy"], "same-origin")

    def test_pages_make_no_external_requests_and_contain_no_scripts_or_inline_styles(self):
        csrf = self.login()
        pages = [self.client.get("/").get_data(as_text=True),
                 self.upload(self.pdf(checking_lines()), csrf=csrf).get_data(as_text=True)]
        for html in pages:
            self.assertNotRegex(html, r"https?://(?!localhost|127\.0\.0\.1)")
            self.assertNotIn("<script", html.lower())
            self.assertNotRegex(html, r'\sstyle="')


class TestUpload(Base):
    def test_good_statement_shows_tie_out_amounts_and_source(self):
        html = self.upload(self.pdf(checking_lines())).get_data(as_text=True)
        self.assertIn("Balances tie out", html)
        self.assertIn("ACME Credit Union", html)
        self.assertIn("+$2,500.00", html)
        self.assertIn("-$84.17", html)
        self.assertIn("p1:", html)

    def test_card_statement(self):
        html = self.upload(self.pdf(card_lines())).get_data(as_text=True)
        self.assertIn("Balances tie out", html)
        self.assertIn("credit card", html)

    def test_rejected_statement_explains_and_flags_lines(self):
        html = self.upload(self.pdf(checking_lines(closing="$2,796.26", bad_line="01/21 MYSTERY VENDOR 12,3.4"))).get_data(as_text=True)
        self.assertIn("Rejected", html)
        self.assertIn("balance mismatch", html)
        self.assertIn("MYSTERY VENDOR", html)
        self.assertIn('class="ln unparsed"', html)
        self.assertIn("<details open>", html)  # extracted text opens automatically on failure

    def test_unknown_layout_offers_verified_draft_config_escaped(self):
        html = self.upload(self.pdf(titlecase_lines())).get_data(as_text=True)
        self.assertIn("No institution config matches", html)
        self.assertIn("Verified draft", html)
        self.assertIn("CONFIG = StatementConfig(", html)
        self.assertIn("(?P&lt;start&gt;", html)       # regex text is HTML-escaped inside the textarea
        self.assertNotIn("(?P<start>", html)
        self.assertIn("--install", html)

    def test_untrusted_pdf_text_and_filename_are_escaped(self):
        evil = checking_lines()
        evil[evil.index("01/03 GROCERY MART #123 84.17")] = "01/03 <IMG SRC=X ONERROR=ALERT(1)> 84.17"
        html = self.upload(self.pdf(evil), filename="x<script>alert(1)<b>.pdf").get_data(as_text=True)
        self.assertNotIn("<IMG", html)
        self.assertIn("&lt;IMG", html)
        self.assertNotIn("<script", html.lower())
        self.assertIn("x&lt;script&gt;alert(1)&lt;b&gt;.pdf", html)

    def test_filename_path_components_are_dropped(self):
        html = self.upload(self.pdf(checking_lines()), filename="../../etc/passwd.pdf").get_data(as_text=True)
        self.assertIn("passwd.pdf", html)
        self.assertNotIn("../../", html)


class TestUploadValidation(Base):
    def test_no_file(self):
        csrf = self.login()
        r = self.client.post("/import", data={"csrf_token": csrf})
        self.assertEqual(r.status_code, 400)
        self.assertIn("Choose a PDF", r.get_data(as_text=True))

    def test_not_a_pdf(self):
        r = self.upload(b"just some text, not a pdf", filename="notes.txt")
        self.assertEqual(r.status_code, 400)
        self.assertIn("look like a PDF", r.get_data(as_text=True))

    def test_oversized_upload_gets_friendly_413(self):
        app = create_app(TOKEN, max_mb=1, db_path=self.db)
        c = app.test_client()
        r = self.upload(b"%PDF-1.4\n" + b"0" * (2 * 1024 * 1024), client=c)
        self.assertEqual(r.status_code, 413)
        self.assertIn("1 MB limit", r.get_data(as_text=True))

    def test_corrupt_pdf_is_an_error_page_not_a_crash(self):
        r = self.upload(b"%PDF-1.4\nthis is garbage, not a real pdf structure")
        self.assertEqual(r.status_code, 200)
        self.assertIn("could not be read", r.get_data(as_text=True))

    def test_uploads_leave_nothing_behind_in_temp(self):
        spool = tempfile.mkdtemp(dir=self.tmp)
        csrf = self.login()
        with mock.patch.object(tempfile, "tempdir", spool):
            self.upload(self.pdf(checking_lines()), csrf=csrf)
            self.upload(b"%PDF-1.4\ngarbage", csrf=csrf)
        self.assertEqual(os.listdir(spool), [])


class TestIndex(Base):
    def test_lists_known_formats_and_has_upload_form(self):
        self.login()
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn("ACME Credit Union (checking)", html)
        self.assertIn("Example Visa (card)", html)
        self.assertIn('enctype="multipart/form-data"', html)
        self.assertIn("Local only", html)


class TestAnalysisDirectly(Base):
    def path(self, lines):
        p = os.path.join(self.tmp, "a.pdf")
        render(lines, p)
        return p

    def test_statuses(self):
        from pathlib import Path
        self.assertEqual(analyze_pdf_file(Path(self.path(checking_lines()))).status, "ok")
        self.assertEqual(analyze_pdf_file(Path(self.path(checking_lines(closing="$1.00")))).status, "rejected")
        self.assertEqual(analyze_pdf_file(Path(self.path(titlecase_lines()))).status, "no_parser")
        blank = os.path.join(self.tmp, "blank.pdf")
        c = canvas.Canvas(blank)
        c.showPage()
        c.save()  # a page with no text at all, like a scan
        a = analyze_pdf_file(Path(blank))
        self.assertEqual(a.status, "error")
        self.assertIn("scanned", a.message)

    def test_marks_and_totals(self):
        from pathlib import Path
        a = analyze_pdf_file(Path(self.path(checking_lines(bad_line="01/21 MYSTERY VENDOR 12,3.4"))))
        self.assertIn("unparsed", a.marks.values())
        self.assertEqual(a.money_in, 250042)
        self.assertEqual(a.money_out, 8417 + 12000 + 50000)


class TestReload(unittest.TestCase):
    """run_server(reload=True): parent picks token + session key once; reloader children reuse them."""

    def run_server(self, child: bool, **kw):
        import contextlib
        from flask import Flask
        from checksum import web
        apps = []
        real_create = web.create_app
        with mock.patch.object(Flask, "run") as run, \
                mock.patch("werkzeug.serving.is_running_from_reloader", return_value=child), \
                mock.patch.object(web, "create_app", side_effect=lambda *a, **k: apps.append(real_create(*a, **k)) or apps[-1]), \
                mock.patch.object(web.webbrowser, "open"), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(web.run_server(open_browser=False, **kw), 0)
        return run, apps[0], out.getvalue()

    def setUp(self):
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("CHECKSUM_RELOAD_TOKEN", None)
        os.environ.pop("CHECKSUM_RELOAD_SECRET", None)

    def test_default_has_no_reloader_and_exports_nothing(self):
        run, _, _ = self.run_server(child=False)
        self.assertFalse(run.call_args.kwargs["use_reloader"])
        self.assertNotIn("CHECKSUM_RELOAD_TOKEN", os.environ)

    def test_parent_overrides_preset_env_and_child_reuses_it(self):
        os.environ["CHECKSUM_RELOAD_TOKEN"] = "attacker-chosen"
        run, parent_app, out = self.run_server(child=False, reload=True)
        self.assertTrue(run.call_args.kwargs["use_reloader"])
        self.assertTrue(any(f.endswith("base.html") for f in run.call_args.kwargs["extra_files"]))
        token = os.environ["CHECKSUM_RELOAD_TOKEN"]
        self.assertNotEqual(token, "attacker-chosen")
        self.assertIn(token, out)

        _, child_app, child_out = self.run_server(child=True, reload=True)
        self.assertEqual(child_out, "")  # URL printed once, not on every reload
        self.assertEqual(child_app.config["SECRET_KEY"], parent_app.config["SECRET_KEY"])
        c = child_app.test_client()
        self.assertEqual(c.get(f"/?token={token}").status_code, 302)  # the printed token still works


if __name__ == "__main__":
    unittest.main()
