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
        page = c.get("/import-folder").get_data(as_text=True)  # a page that always has a form
        return re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)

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
        r = self.client.get("/check")  # the old start page now redirects to the Import page's single-statement section
        self.assertEqual((r.status_code, r.headers["Location"]), (302, "/import-folder#single"))
        html = self.client.get("/import-folder").get_data(as_text=True)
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


class TestServeKeys(unittest.TestCase):
    """serve keeps one token + session key in the private data folder: restarts and --reload children reuse them,
    an open tab stays signed in, no browser tab is opened unless asked, and --new-token replaces them."""

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home = t.name
        env = mock.patch.dict(os.environ, {"CHECKSUM_HOME": self.home})
        env.start()
        self.addCleanup(env.stop)

    def run_server(self, child: bool = False, **kw):
        import contextlib
        from flask import Flask
        from checksum import web
        apps = []
        real_create = web.create_app
        with mock.patch.object(Flask, "run") as run, \
                mock.patch("werkzeug.serving.is_running_from_reloader", return_value=child), \
                mock.patch.object(web, "create_app", side_effect=lambda *a, **k: apps.append(real_create(*a, **k)) or apps[-1]), \
                mock.patch.object(web.webbrowser, "open") as browser, \
                mock.patch.object(web.threading, "Timer", side_effect=lambda d, fn, args: mock.Mock(start=lambda: fn(*args))), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(web.run_server(**kw), 0)
        token = re.search(r"token=(\S+)", out.getvalue())
        return run, apps[0], out.getvalue(), browser, token.group(1) if token else None

    def test_restart_keeps_the_url_and_the_open_tab_signed_in(self):
        _, first, _, browser, token = self.run_server()
        browser.assert_not_called()  # no new browser tab by default
        tab = first.test_client()
        self.assertEqual(tab.get(f"/?token={token}").status_code, 302)
        cookie = tab.get_cookie("checksum_session").value
        _, second, _, _, token2 = self.run_server()  # "restart"
        self.assertEqual(token2, token)
        refreshed = second.test_client()  # same browser tab (same cookie), new server process
        refreshed.set_cookie("checksum_session", cookie, domain="localhost")
        self.assertEqual(refreshed.get("/").status_code, 200)  # still signed in: just refresh
        self.assertEqual(second.test_client().get("/").status_code, 403)  # a tab without the cookie isn't
        mode = os.stat(os.path.join(self.home, "web-keys.json")).st_mode & 0o777
        self.assertEqual(mode, 0o600)

    def test_open_flag_opens_the_browser_once(self):
        _, _, _, browser, token = self.run_server(open_browser=True)
        browser.assert_called_once()
        self.assertIn(token, browser.call_args.args[0])

    def test_new_token_replaces_keys_and_reload_children_reuse_them(self):
        _, old, _, _, token = self.run_server()
        run, parent, out, _, new = self.run_server(reload=True, new_token=True)
        self.assertNotEqual(new, token)
        self.assertIn("New access token", out)
        self.assertEqual(old.test_client().get("/").status_code, 403)
        self.assertNotEqual(parent.config["SECRET_KEY"], old.config["SECRET_KEY"])
        self.assertTrue(run.call_args.kwargs["use_reloader"])
        self.assertTrue(any(f.endswith("base.html") for f in run.call_args.kwargs["extra_files"]))
        _, child, child_out, _, _ = self.run_server(child=True, reload=True, new_token=True)
        self.assertEqual(child_out, "")  # printed once, and a reload doesn't rotate the token again
        self.assertEqual(child.config["SECRET_KEY"], parent.config["SECRET_KEY"])
        self.assertEqual(child.test_client().get(f"/?token={new}").status_code, 302)

    def test_damaged_key_file_is_replaced(self):
        with open(os.path.join(self.home, "web-keys.json"), "w") as f:
            f.write("{not json")
        _, _, _, _, token = self.run_server()
        self.assertTrue(token and len(token) >= 32)


if __name__ == "__main__":
    unittest.main()


class TestThemeSwitch(Base):
    def switch(self, theme, nxt="/reconcile", csrf=None):
        return self.client.post("/theme", data={"csrf_token": self.csrf if csrf is None else csrf, "theme": theme,
                                                "next": nxt})

    def setUp(self):
        super().setUp()
        self.csrf = self.login()

    def test_choice_is_remembered_and_rendered(self):
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn('<html lang="en">', html)  # system: no attribute, CSS follows the OS
        self.assertIn('value="system" aria-pressed="true"', html)
        self.assertIn('name="next" value="/"', html)
        r = self.switch("dark")
        self.assertEqual((r.status_code, r.headers["Location"]), (302, "/reconcile"))
        cookie = r.headers["Set-Cookie"]
        for part in ("checksum_theme=dark", "HttpOnly", "SameSite=Strict", "Path=/"):
            self.assertIn(part, cookie)
        html = self.client.get("/review?month=2026-03").get_data(as_text=True)
        self.assertIn('<html lang="en" data-theme="dark">', html)
        self.assertIn('value="dark" aria-pressed="true"', html)
        self.assertIn('name="next" value="/review?month=2026-03"', html)  # comes back to the same page
        self.switch("system")
        self.assertIn('<html lang="en">', self.client.get("/").get_data(as_text=True))

    def test_bad_values_and_no_open_redirect(self):
        self.assertEqual(self.switch("purple").status_code, 400)
        for evil in ("//evil.example/x", "https://evil.example", "/\\\\evil.example", "javascript:alert(1)"):
            self.assertEqual(self.switch("light", nxt=evil).headers["Location"], "/", evil)
        self.assertEqual(self.switch("dark", csrf="bad").status_code, 403)
        self.client.set_cookie("checksum_theme", "<script>", domain="localhost")
        self.assertIn('<html lang="en">', self.client.get("/").get_data(as_text=True))  # junk cookie: ignored
