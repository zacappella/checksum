"""Backups: consistent copies, encryption, retention, restore, config and the Overview. Never touches the real
keychain or data folder: passphrases are passed in or patched."""
import io
import contextlib
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from checksum import backup as bk
from checksum.config import load_backup_offsite, set_backup_offsite
from checksum.store import Store
from tests.test_web_store import Base as WebBase

PP = "correct horse battery staple"


class Temp(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home = Path(t.name)
        self.db = self.home / "checksum.db"
        with Store(self.db) as st:
            st.create_account("Joint checking", "Test Bank", "bank", "joint")
        self.off = self.home / "offsite"
        self.off.mkdir()
        patch = mock.patch.object(bk, "get_passphrase", return_value=None)  # never the real keychain
        patch.start()
        self.addCleanup(patch.stop)


class TestCopies(Temp):
    def test_snapshot_is_checked_and_private(self):
        snap = bk.snapshot(self.db, self.home / "backups" / "x.db")
        self.assertEqual(snap.manifest["counts"]["accounts"], 1)
        self.assertEqual(os.stat(snap.path).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(snap.path.parent).st_mode & 0o777, 0o700)
        (self.home / "junk.db").write_bytes(b"not a database at all, just some bytes" * 50)
        with self.assertRaises(bk.BackupError):
            bk.verify(self.home / "junk.db")

    def test_encryption(self):
        data = b"some database bytes" * 1000
        blob = bk.encrypt(data, {"schema": 10}, PP)
        self.assertNotIn(b"some database bytes", blob)
        meta, back = bk.decrypt(blob, PP)
        self.assertEqual((back, meta["schema"]), (data, 10))
        with self.assertRaisesRegex(bk.BackupError, "wrong passphrase"):
            bk.decrypt(blob, PP + "!")
        tampered = bytearray(blob)
        tampered[-5] ^= 1
        with self.assertRaises(bk.BackupError):
            bk.decrypt(bytes(tampered), PP)
        with self.assertRaisesRegex(bk.BackupError, "not a Checksum backup"):
            bk.decrypt(b"hello", PP)

    def test_retention(self):
        now = datetime(2026, 11, 28, 12, tzinfo=timezone.utc)
        stamps = sorted(now - timedelta(hours=6 * i) for i in range(4 * 400))  # four a day for 400 days
        keep = bk.to_keep(stamps, now)
        self.assertTrue(set(stamps[-5:]) <= keep)  # the 5 newest, though four of them are from today
        self.assertLessEqual(len(keep), 5 + 7 + 4 + 12)
        self.assertTrue(any(now - t > timedelta(days=300) for t in keep))  # monthly copies reach back a year
        self.assertFalse(any(now - t > timedelta(days=12 * 31) for t in keep))


class TestRun(Temp):
    def test_local_and_encrypted_offsite(self):
        st = bk.run(self.db, self.home, self.off, passphrase=PP)
        self.assertIsNone(st["offsite"]["error"])
        ckb = self.off / st["offsite"]["file"]
        self.assertTrue(ckb.name.endswith(".ckb"))
        self.assertEqual(os.stat(ckb).st_mode & 0o777, 0o600)
        self.assertEqual(bk.decrypt(ckb.read_bytes(), PP)[1], (self.home / "backups" / st["local"]["file"]).read_bytes())
        self.assertFalse(bk.due(self.home))
        self.assertEqual(bk.health(self.home, self.off), [])

    def test_offsite_problems_are_recorded_not_raised(self):
        st = bk.run(self.db, self.home, self.off)  # no passphrase anywhere
        self.assertIn("no passphrase", st["offsite"]["error"])
        self.assertTrue((self.home / "backups" / st["local"]["file"]).exists())  # the local copy still counts
        self.assertEqual(bk.health(self.home, self.off)[0][0], "bad")
        st = bk.run(self.db, self.home, self.home / "gone", passphrase=PP)
        self.assertIn("isn't there", st["offsite"]["error"])

    def test_health(self):
        self.assertEqual([lvl for lvl, _ in bk.health(self.home, None)], ["warn", "info"])  # none yet, no off-laptop
        bk.run(self.db, self.home, self.off, passphrase=PP)
        later = datetime.now(timezone.utc) + timedelta(days=3)
        self.assertEqual(len(bk.health(self.home, self.off, now=later)), 2)  # both stale
        self.assertTrue(bk.due(self.home, now=later))


class TestFailures(Temp):
    def test_a_failed_backup_is_recorded_logged_and_cleared_by_the_next(self):
        bk.run(self.db, self.home, None)
        worked = bk.read_status(self.home)["local"]["at"]
        with mock.patch.object(bk, "prune", side_effect=ModuleNotFoundError("No module named 'example'")):
            with self.assertRaises(ModuleNotFoundError):
                bk.run(self.db, self.home, None)
        st = bk.read_status(self.home)
        self.assertEqual(st["local"]["at"], worked)  # the last one that worked is still known
        self.assertIn("No module named 'example'", st["failure"]["error"])
        level, text = bk.health(self.home, None)[0]
        self.assertEqual(level, "bad")
        self.assertIn("No module named 'example'", text)
        log = bk.log_file(self.home)
        self.assertIn(str(log), text)
        written = log.read_text()
        self.assertIn("backup failed: ModuleNotFoundError: No module named 'example'", written)
        self.assertIn("Traceback (most recent call last)", written)
        self.assertIn(f"process {os.getpid()}", written)
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)
        bk.run(self.db, self.home, None)
        self.assertNotIn("failure", bk.read_status(self.home))
        self.assertEqual(log.read_text(), written)  # kept, to look into later

    def test_python_replaced_while_running_says_restart(self):
        with mock.patch.object(bk.os, "__file__", str(self.home / "gone" / "os.py")):
            bk.record_failure(self.home, ModuleNotFoundError("No module named '_strptime'"))
        self.assertIn("restart Checksum", bk.health(self.home, None)[0][1])

    def test_offsite_failures_are_logged(self):
        bk.run(self.db, self.home, self.home / "gone", passphrase=PP)
        self.assertIn("off-laptop copy failed: the off-laptop folder", bk.log_file(self.home).read_text())

    def test_the_log_stays_small_and_never_raises(self):
        log = bk.log_file(self.home)
        log.parent.mkdir()
        log.write_bytes(b"x" * (bk.LOG_MAX + 1))
        bk.record_failure(self.home, ValueError("newest"))
        self.assertLess(log.stat().st_size, bk.LOG_MAX)
        self.assertIn("newest", log.read_text())
        log.unlink()
        log.mkdir()  # can't be written
        with contextlib.redirect_stderr(io.StringIO()) as err:
            bk.record_failure(self.home, ValueError("other"))
        self.assertIn("Couldn't write the backup log", err.getvalue())
        self.assertIn("other", bk.read_status(self.home)["failure"]["error"])


class TestRestore(Temp):
    def test_restore_keeps_the_current_database(self):
        st = bk.run(self.db, self.home, self.off, passphrase=PP)
        with Store(self.db) as s:
            s.create_account("Added later", "Test Bank", "bank", "me")
        Path(f"{self.db}-wal").write_bytes(b"stale")
        manifest, aside = bk.restore(self.off / st["offsite"]["file"], self.db, PP)
        self.assertEqual(manifest["counts"]["accounts"], 1)
        self.assertFalse(Path(f"{self.db}-wal").exists())
        with Store(self.db) as s:
            self.assertEqual([a.name for a in s.accounts()], ["Joint checking"])
        with sqlite3.connect(aside) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM accounts").fetchone()[0], 2)
        with self.assertRaises(bk.BackupError):
            bk.open_backup(self.off / st["offsite"]["file"], "wrong passphrase!!")


class TestConfig(unittest.TestCase):
    def test_set_and_load_offsite(self):
        with tempfile.TemporaryDirectory() as t:
            cfg = Path(t) / "config.toml"
            self.assertIsNone(load_backup_offsite(cfg))
            set_backup_offsite("/tmp/a b", cfg)
            self.assertEqual(load_backup_offsite(cfg), Path("/tmp/a b"))
            cfg.write_text('[sheet]\nsource = "csv"\n\n[backup]\n# a comment\noffsite = "/old"\n\n[statements]\nfolder = "/s"\n')
            set_backup_offsite("/new", cfg)
            text = cfg.read_text()
            self.assertEqual(load_backup_offsite(cfg), Path("/new"))
            self.assertIn('[sheet]\nsource = "csv"', text)
            self.assertIn('folder = "/s"', text)
            self.assertIn("# a comment", text)
            self.assertEqual(text.count("offsite"), 1)


class TestCli(unittest.TestCase):
    def test_backup_status_and_restore(self):
        from checksum.cli import main
        with tempfile.TemporaryDirectory() as t, mock.patch.dict(os.environ, {"CHECKSUM_HOME": t}), \
                mock.patch.object(bk, "get_passphrase", return_value=None):
            with Store(Path(t) / "checksum.db") as st:
                st.create_account("Joint checking", "Test Bank", "bank", "joint")
                st.add_log_entry(date(2026, 10, 5), -450, "Corner Cafe", "Coffee")
                st.add_bill("Gym", "Fitness", -4000, None, "2026-10")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main(["backup"]), 0)
                self.assertEqual(main(["backup", "--status"]), 0)
            self.assertIn("0 transaction(s), 1 Checksum log entry, 1 bill(s), 0 spreadsheet row(s)", out.getvalue())
            self.assertIn("No off-laptop copy", out.getvalue())
            self.assertIn("not set up", out.getvalue())
            copy = next((Path(t) / "backups").glob("checksum-*.db"))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main(["restore", str(copy), "--yes"]), 0)
            self.assertIn("1 Checksum log entry, 1 bill(s)", out.getvalue())
            self.assertTrue(list(Path(t).glob("checksum.db.before-restore-*")))


class TestOverview(WebBase):
    def test_automatic_backup_and_health(self):
        from checksum.web import create_app
        from tests.test_web_store import TOKEN
        app = create_app(TOKEN, db_path=self.db, config_loader=lambda: self.cfg, backups=True)
        client = app.test_client()
        client.get(f"/?token={TOKEN}")  # signs in (and redirects); the next page starts the due backup
        client.get("/accounts")
        for th in threading.enumerate():
            if th.name == "checksum-backup":
                th.join(10)
        home = Path(self.db).parent
        self.assertTrue(list((home / "backups").glob("checksum-*.db")))
        html = client.get("/").get_data(as_text=True)
        self.assertIn('id="backups"', html)
        self.assertIn("Off-laptop backups aren&#39;t set up", html)
        self.assertNotIn('id="backups"', self.client.get("/").get_data(as_text=True))  # off by default (tests)

    def test_a_failure_shows_and_isnt_retried_on_every_page(self):
        from checksum.web import create_app
        from tests.test_web_store import TOKEN

        def visit(client, url):
            html = client.get(url).get_data(as_text=True)
            for th in threading.enumerate():
                if th.name == "checksum-backup":
                    th.join(10)
            return html

        def new_client():
            c = create_app(TOKEN, db_path=self.db, config_loader=lambda: self.cfg, backups=True).test_client()
            c.get(f"/?token={TOKEN}")
            return c

        with mock.patch.object(bk, "_run", side_effect=OSError("disk trouble")) as run, \
                contextlib.redirect_stderr(io.StringIO()):
            client = new_client()
            for url in ("/accounts", "/accounts", "/accounts"):
                visit(client, url)
            self.assertEqual(run.call_count, 1)
            html = visit(client, "/")
            self.assertIn("The last backup failed: OSError: disk trouble", html)
            self.assertIn("failed just now", html)
            with mock.patch("checksum.web.time.monotonic", return_value=time.monotonic() + 3700):
                visit(client, "/accounts")
            self.assertEqual(run.call_count, 2)  # an hour later
        client = new_client()  # a restart tries again at once
        visit(client, "/accounts")
        self.assertNotIn("The last backup failed", visit(client, "/"))


if __name__ == "__main__":
    unittest.main()
