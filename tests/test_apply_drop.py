import importlib.util
import io
import os
import subprocess
import tarfile
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "apply_drop", Path(__file__).resolve().parent.parent / "scripts" / "apply_drop.py"
)
apply_drop = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(apply_drop)

GIT = ["git", "-c", "user.email=t@t.t", "-c", "user.name=t"]


def make_tar(path: Path, files: dict[str, bytes], mode="w:gz", extra=None):
    with tarfile.open(path, mode) as tf:
        for name, data in files.items():
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            ti.mode = 0o644
            tf.addfile(ti, io.BytesIO(data))
        for ti in extra or []:
            tf.addfile(ti)


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.dest = self.root / "proj"
        self.dest.mkdir()
        self.dl = self.root / "dl"
        self.dl.mkdir()

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = apply_drop.main([str(a) for a in args])
        return code, out.getvalue(), err.getvalue()

    def init_repo(self, files: dict[str, str]):
        for n, c in files.items():
            (self.dest / n).write_text(c)
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=self.dest, check=True)
        subprocess.run(["git", "add", "-A"], cwd=self.dest, check=True)
        subprocess.run([*GIT, "commit", "-qm", "init"], cwd=self.dest, check=True)


class TestTar(Base):
    def test_applies_and_deletes_download(self):
        drop = self.dl / "checksum-x.tar.gz"
        make_tar(drop, {"./a.txt": b"A", "./pkg/b.py": b"B"})
        code, out, _ = self.run_main(drop, "--dest", self.dest)
        self.assertEqual(code, 0, out)
        self.assertEqual((self.dest / "pkg/b.py").read_bytes(), b"B")
        self.assertFalse(drop.exists())
        self.assertIn("2 new", out)

    def test_detects_by_content_not_extension(self):
        drop = self.dl / "weird-name.bin"
        make_tar(drop, {"a.txt": b"A"}, mode="w:xz")
        self.assertEqual(self.run_main(drop, "--dest", self.dest)[0], 0)
        self.assertTrue((self.dest / "a.txt").exists())

    def test_strip_wrapper_directory(self):
        drop = self.dl / "w.tar.gz"
        make_tar(drop, {"wrapper/a.txt": b"A"})
        self.assertEqual(self.run_main(drop, "--dest", self.dest, "--strip", "1")[0], 0)
        self.assertTrue((self.dest / "a.txt").exists())

    def test_unchanged_files_skipped_modified_overwritten(self):
        (self.dest / "same.txt").write_text("S")
        (self.dest / "mod.txt").write_text("old")
        drop = self.dl / "d.tar.gz"
        make_tar(drop, {"same.txt": b"S", "mod.txt": b"new"})
        code, out, _ = self.run_main(drop, "--dest", self.dest)
        self.assertEqual(code, 0)
        self.assertIn("1 modified, 1 unchanged", out)
        self.assertEqual((self.dest / "mod.txt").read_text(), "new")

    def test_path_traversal_rejected_nothing_written_download_kept(self):
        drop = self.dl / "evil.tar.gz"
        make_tar(drop, {"ok.txt": b"x", "../escape.txt": b"x"})
        code, _, err = self.run_main(drop, "--dest", self.dest)
        self.assertEqual(code, 1)
        self.assertIn("unsafe path", err)
        self.assertFalse((self.dest / "ok.txt").exists())
        self.assertFalse((self.root / "escape.txt").exists())
        self.assertTrue(drop.exists())

    def test_absolute_path_and_symlink_rejected(self):
        drop = self.dl / "abs.tar.gz"
        make_tar(drop, {"/etc/x": b"x"})
        self.assertEqual(self.run_main(drop, "--dest", self.dest)[0], 1)
        link = tarfile.TarInfo("link")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
        drop2 = self.dl / "sym.tar.gz"
        make_tar(drop2, {"a.txt": b"x"}, extra=[link])
        code, _, err = self.run_main(drop2, "--dest", self.dest)
        self.assertEqual(code, 1)
        self.assertIn("non-regular", err)
        self.assertFalse((self.dest / "a.txt").exists())

    def test_git_dir_in_archive_is_ignored(self):
        drop = self.dl / "g.tar.gz"
        make_tar(drop, {".git/config": b"evil", "a.txt": b"A"})
        self.assertEqual(self.run_main(drop, "--dest", self.dest)[0], 0)
        self.assertFalse((self.dest / ".git").exists())

    def test_refuses_to_overwrite_uncommitted_changes(self):
        self.init_repo({"a.txt": "committed"})
        (self.dest / "a.txt").write_text("my local edit")
        drop = self.dl / "d.tar.gz"
        make_tar(drop, {"a.txt": b"from drop", "b.txt": b"B"})
        code, _, err = self.run_main(drop, "--dest", self.dest)
        self.assertEqual(code, 1)
        self.assertIn("uncommitted", err)
        self.assertEqual((self.dest / "a.txt").read_text(), "my local edit")
        self.assertFalse((self.dest / "b.txt").exists())
        self.assertTrue(drop.exists())
        self.assertEqual(self.run_main(drop, "--dest", self.dest, "--force")[0], 0)
        self.assertEqual((self.dest / "a.txt").read_text(), "from drop")

    def test_clean_tracked_file_may_be_overwritten(self):
        self.init_repo({"a.txt": "committed"})
        drop = self.dl / "d.tar.gz"
        make_tar(drop, {"a.txt": b"v2"})
        self.assertEqual(self.run_main(drop, "--dest", self.dest)[0], 0)
        self.assertEqual((self.dest / "a.txt").read_text(), "v2")

    def test_dry_run_changes_nothing(self):
        drop = self.dl / "d.tar.gz"
        make_tar(drop, {"a.txt": b"A"})
        code, out, _ = self.run_main(drop, "--dest", self.dest, "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("Would apply", out)
        self.assertFalse((self.dest / "a.txt").exists())
        self.assertTrue(drop.exists())

    def test_keep_flag(self):
        drop = self.dl / "d.tar.gz"
        make_tar(drop, {"a.txt": b"A"})
        self.assertEqual(self.run_main(drop, "--dest", self.dest, "--keep")[0], 0)
        self.assertTrue(drop.exists())


class TestPatch(Base):
    def make_patch(self) -> Path:
        self.init_repo({"a.txt": "line1\nline2\n"})
        (self.dest / "a.txt").write_text("line1\nline2 changed\n")
        (self.dest / "new.txt").write_text("hello\n")
        subprocess.run(["git", "add", "-A"], cwd=self.dest, check=True)
        diff = subprocess.run(["git", "diff", "--cached"], cwd=self.dest, capture_output=True, check=True).stdout
        subprocess.run(["git", "reset", "-q", "--hard"], cwd=self.dest, check=True)
        subprocess.run(["git", "clean", "-fdq"], cwd=self.dest, check=True)
        patch = self.dl / "changes.patch"
        patch.write_bytes(diff)
        return patch

    def test_applies_and_deletes_patch(self):
        patch = self.make_patch()
        code, out, err = self.run_main(patch, "--dest", self.dest)
        self.assertEqual(code, 0, err)
        self.assertEqual((self.dest / "a.txt").read_text(), "line1\nline2 changed\n")
        self.assertTrue((self.dest / "new.txt").exists())
        self.assertFalse(patch.exists())

    def test_patch_that_does_not_apply_is_kept_and_nothing_changes(self):
        patch = self.make_patch()
        (self.dest / "a.txt").write_text("totally different\n")
        code, _, err = self.run_main(patch, "--dest", self.dest)
        self.assertEqual(code, 1)
        self.assertTrue(patch.exists())
        self.assertEqual((self.dest / "a.txt").read_text(), "totally different\n")
        self.assertFalse((self.dest / "new.txt").exists())

    def test_patch_dry_run(self):
        patch = self.make_patch()
        code, out, _ = self.run_main(patch, "--dest", self.dest, "-n")
        self.assertEqual(code, 0)
        self.assertIn("Would apply patch", out)
        self.assertFalse((self.dest / "new.txt").exists())
        self.assertTrue(patch.exists())

    def test_patch_needs_git_repo(self):
        patch = self.dl / "p.patch"
        patch.write_text("diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n")
        code, _, err = self.run_main(patch, "--dest", self.dest)
        self.assertEqual(code, 1)
        self.assertIn("not a git repository", err)


class TestDiscovery(Base):
    def test_unknown_file_type_rejected(self):
        f = self.dl / "notes.txt"
        f.write_text("just some text\n")
        code, _, err = self.run_main(f, "--dest", self.dest)
        self.assertEqual(code, 1)
        self.assertIn("neither", err)
        self.assertTrue(f.exists())

    def test_auto_picks_newest_matching_download(self):
        old, new = self.dl / "checksum-old.tar.gz", self.dl / "checksum-new (1).tar.gz"
        make_tar(old, {"which.txt": b"old"})
        make_tar(new, {"which.txt": b"new"})
        os.utime(old, (1000, 1000))
        (self.dl / "unrelated.tar.gz").write_bytes(b"ignored")
        code, _, _ = self.run_main("--downloads", self.dl, "--dest", self.dest, "--yes")
        self.assertEqual(code, 0)
        self.assertEqual((self.dest / "which.txt").read_text(), "new")
        self.assertFalse(new.exists())
        self.assertTrue(old.exists())

    def test_nothing_to_do_exit_code(self):
        code, _, err = self.run_main("--downloads", self.dl, "--dest", self.dest, "--yes")
        self.assertEqual(code, 2)
        self.assertIn("Nothing to do", err)


if __name__ == "__main__":
    unittest.main()
